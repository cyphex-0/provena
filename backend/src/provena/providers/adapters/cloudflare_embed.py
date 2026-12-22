from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING

import httpx

from provena.core.http_client import create_ssrf_safe_client
from provena.core.logging import registered_secret
from provena.providers.adapters.base import (
    MAX_EMBED_BATCH_SIZE,
    AdapterCallContext,
    EmbeddingAdapter,
    EmbeddingRequest,
    EmbeddingResponse,
    ProviderCallError,
    TokenUsage,
    batch_items,
    elapsed_ms,
    ensure_ok_response,
    parse_json_response,
    truncate_and_normalize_vector,
    validate_adapter_base_url,
)
from provena.providers.credentials import build_auth_headers

if TYPE_CHECKING:
    from provena.core.config import Settings
    from provena.core.http_client import HostResolver

SleepFn = Callable[[float], Awaitable[None]]


class CloudflareEmbedAdapter(EmbeddingAdapter):
    """Cloudflare Workers AI embedding adapter with bounded batching (<=32) and retry/backoff."""

    def __init__(
        self,
        settings: Settings,
        *,
        max_retries: int = 2,
        base_backoff_seconds: float = 0.5,
        max_retry_delay_seconds: float = 5.0,
        sleep_fn: SleepFn = asyncio.sleep,
    ) -> None:
        if max_retries < 0:
            msg = "max_retries must be non-negative."
            raise ValueError(msg)
        if base_backoff_seconds <= 0:
            msg = "base_backoff_seconds must be positive."
            raise ValueError(msg)
        if max_retry_delay_seconds < base_backoff_seconds:
            msg = "max_retry_delay_seconds must be >= base_backoff_seconds."
            raise ValueError(msg)
        self._settings = settings
        self._max_retries = max_retries
        self._base_backoff_seconds = base_backoff_seconds
        self._max_retry_delay_seconds = max_retry_delay_seconds
        self._sleep_fn = sleep_fn

    def _compute_retry_delay(self, attempt: int, retry_after_seconds: int | None) -> float:
        backoff = self._base_backoff_seconds * (2**attempt)
        candidate = float(retry_after_seconds) if retry_after_seconds is not None else backoff
        return min(self._max_retry_delay_seconds, max(self._base_backoff_seconds, candidate))

    def _extract_batch_vectors(
        self,
        data: dict[str, object],
        *,
        ctx: AdapterCallContext,
        expected_count: int,
        request: EmbeddingRequest,
    ) -> list[list[float]]:
        profile = request.profile
        if data.get("success") is False:
            raise ProviderCallError(
                provider_id=ctx.provider.id,
                model_id=ctx.model_id,
                reason_code="provider_5xx",
                message="Workers AI reported unsuccessful embedding response.",
                retryable=True,
                triggers_cooldown=True,
            )
        result = data.get("result")
        raw_vectors = result.get("data") if isinstance(result, dict) else None
        if not isinstance(raw_vectors, list) or len(raw_vectors) != expected_count:
            raise ProviderCallError(
                provider_id=ctx.provider.id,
                model_id=ctx.model_id,
                reason_code="invalid_response",
                message="Workers AI embedding count did not match input batch.",
                retryable=True,
                triggers_cooldown=False,
            )
        vectors: list[list[float]] = []
        for vec in raw_vectors:
            if not isinstance(vec, list):
                raise ProviderCallError(
                    provider_id=ctx.provider.id,
                    model_id=ctx.model_id,
                    reason_code="invalid_response",
                    message="Workers AI embedding vector was not a list.",
                    retryable=True,
                    triggers_cooldown=False,
                )
            vectors.append(
                truncate_and_normalize_vector(
                    vec,
                    native_dims=profile.native_dims,
                    target_dims=profile.indexed_dims,
                    mrl_truncate_to=profile.mrl_truncate_to,
                    normalization_mode=profile.normalization_mode,
                    provider_id=ctx.provider.id,
                    model_id=ctx.model_id,
                )
            )
        return vectors

    async def _post_batch_with_retry(  # noqa: PLR0913 — explicit per-batch retry args
        self,
        client: httpx.AsyncClient,
        *,
        url: str,
        headers: dict[str, str],
        ctx: AdapterCallContext,
        texts: list[str],
        request: EmbeddingRequest,
    ) -> list[list[float]]:
        last_err: ProviderCallError | None = None

        for attempt in range(self._max_retries + 1):
            try:
                response = await client.post(url, headers=headers, json={"text": texts})
                ensure_ok_response(response, provider_id=ctx.provider.id, model_id=ctx.model_id)
                data = parse_json_response(
                    response, provider_id=ctx.provider.id, model_id=ctx.model_id
                )
                vectors = self._extract_batch_vectors(
                    data, ctx=ctx, expected_count=len(texts), request=request
                )
            except httpx.TimeoutException:
                last_err = ProviderCallError(
                    provider_id=ctx.provider.id,
                    model_id=ctx.model_id,
                    reason_code="timeout",
                    message=f"Provider '{ctx.provider.id}' embedding request timed out.",
                    retryable=True,
                    triggers_cooldown=True,
                )
            except httpx.HTTPError:
                last_err = ProviderCallError(
                    provider_id=ctx.provider.id,
                    model_id=ctx.model_id,
                    reason_code="connection_error",
                    message=f"Provider '{ctx.provider.id}' embedding connection failed.",
                    retryable=True,
                    triggers_cooldown=True,
                )
            except ProviderCallError as exc:
                if not exc.retryable or exc.reason_code not in {
                    "rate_limited",
                    "provider_5xx",
                    "timeout",
                    "connection_error",
                }:
                    raise
                last_err = exc
            else:
                return vectors

            if attempt < self._max_retries:
                delay = self._compute_retry_delay(attempt, last_err.retry_after_seconds)
                await self._sleep_fn(delay)

        assert last_err is not None  # noqa: S101 — guaranteed after >=1 attempt
        raise last_err

    async def embed(
        self,
        ctx: AdapterCallContext,
        request: EmbeddingRequest,
        *,
        api_key: str,
        http_transport: httpx.AsyncBaseTransport | None = None,
        resolver: HostResolver | None = None,
    ) -> EmbeddingResponse:
        account_id = (ctx.account_id or "").strip()
        if not account_id:
            raise ProviderCallError(
                provider_id=ctx.provider.id,
                model_id=ctx.model_id,
                reason_code="model_unavailable",
                message="Cloudflare account ID is not configured.",
                retryable=True,
                triggers_cooldown=False,
            )

        base_url = validate_adapter_base_url(ctx, settings=self._settings)
        url = f"{base_url}/accounts/{account_id}/ai/run/{ctx.model_id}"
        headers = build_auth_headers(ctx.provider, api_key)
        batches = batch_items(
            request.texts,
            request.profile.batch_size,
            max_batch_size=MAX_EMBED_BATCH_SIZE,
        )
        start = time.perf_counter()
        all_vectors: list[list[float]] = []

        with registered_secret(api_key):
            async with create_ssrf_safe_client(
                allow_private=self._settings.ALLOW_PRIVATE_CUSTOM_ENDPOINTS,
                allow_http=self._settings.ALLOW_HTTP_CUSTOM_ENDPOINTS,
                connect_timeout=ctx.connect_timeout,
                read_timeout=ctx.read_timeout,
                resolver=resolver,
                transport=http_transport,
            ) as client:
                for batch in batches:
                    vectors = await self._post_batch_with_retry(
                        client,
                        url=url,
                        headers=headers,
                        ctx=ctx,
                        texts=batch,
                        request=request,
                    )
                    all_vectors.extend(vectors)

        return EmbeddingResponse(
            vectors=all_vectors,
            dimensions=request.profile.indexed_dims,
            provider_id=ctx.provider.id,
            model_id=ctx.model_id,
            space_key=request.profile.space_key,
            usage=TokenUsage(),
            latency_ms=elapsed_ms(start),
        )
