from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any

import httpx

from provena.core.http_client import create_ssrf_safe_client
from provena.core.logging import registered_secret
from provena.providers.adapters.base import (
    AdapterCallContext,
    EmbeddingAdapter,
    EmbeddingRequest,
    EmbeddingResponse,
    ProviderCallError,
    RerankAdapter,
    RerankItem,
    RerankRequest,
    RerankResponse,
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


def _parse_rerank_results(
    data: dict[str, Any],
    *,
    doc_count: int,
    provider_id: str,
    model_id: str,
) -> list[RerankItem]:
    raw_results = data.get("results")
    if not isinstance(raw_results, list):
        raise ProviderCallError(
            provider_id=provider_id,
            model_id=model_id,
            reason_code="invalid_response",
            message=f"Provider '{provider_id}' rerank response missing 'results'.",
            retryable=True,
            triggers_cooldown=False,
        )
    items: list[RerankItem] = []
    for entry in raw_results:
        if not isinstance(entry, dict):
            continue
        raw_idx = entry.get("index")
        raw_score = entry.get("relevance_score")
        if (
            isinstance(raw_idx, bool)
            or not isinstance(raw_idx, int)
            or raw_idx < 0
            or raw_idx >= doc_count
        ):
            raise ProviderCallError(
                provider_id=provider_id,
                model_id=model_id,
                reason_code="invalid_response",
                message="Rerank result index out of bounds.",
                retryable=True,
                triggers_cooldown=False,
            )
        if isinstance(raw_score, bool) or not isinstance(raw_score, (int, float)):
            raise ProviderCallError(
                provider_id=provider_id,
                model_id=model_id,
                reason_code="invalid_response",
                message="Rerank result missing numeric relevance_score.",
                retryable=True,
                triggers_cooldown=False,
            )
        items.append(RerankItem(index=raw_idx, relevance_score=float(raw_score)))
    items.sort(key=lambda x: x.relevance_score, reverse=True)
    return items


def _transport_error(
    exc: Exception,
    *,
    provider_id: str,
    model_id: str,
) -> ProviderCallError:
    if isinstance(exc, httpx.TimeoutException):
        return ProviderCallError(
            provider_id=provider_id,
            model_id=model_id,
            reason_code="timeout",
            message=f"Provider '{provider_id}' request timed out.",
            retryable=True,
            triggers_cooldown=True,
        )
    return ProviderCallError(
        provider_id=provider_id,
        model_id=model_id,
        reason_code="connection_error",
        message=f"Provider '{provider_id}' connection failed.",
        retryable=True,
        triggers_cooldown=True,
    )


class JinaAdapter(EmbeddingAdapter, RerankAdapter):
    """Jina AI multilingual embedding and 2nd-stage rerank adapter."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    async def embed(
        self,
        ctx: AdapterCallContext,
        request: EmbeddingRequest,
        *,
        api_key: str,
        http_transport: httpx.AsyncBaseTransport | None = None,
        resolver: HostResolver | None = None,
    ) -> EmbeddingResponse:
        if not api_key.strip():
            raise ProviderCallError(
                provider_id=ctx.provider.id,
                model_id=ctx.model_id,
                reason_code="model_unavailable",
                message="Jina API key is not configured.",
                retryable=True,
                triggers_cooldown=False,
            )
        base_url = validate_adapter_base_url(ctx, settings=self._settings)
        url = f"{base_url}/embeddings"
        headers = build_auth_headers(ctx.provider, api_key)
        profile = request.profile
        task = "retrieval.query" if request.input_type == "query" else "retrieval.passage"
        batches = batch_items(request.texts, profile.batch_size)
        start = time.perf_counter()
        all_vectors: list[list[float]] = []
        total_tokens = 0

        with registered_secret(api_key):
            try:
                async with create_ssrf_safe_client(
                    allow_private=self._settings.ALLOW_PRIVATE_CUSTOM_ENDPOINTS,
                    allow_http=self._settings.ALLOW_HTTP_CUSTOM_ENDPOINTS,
                    connect_timeout=ctx.connect_timeout,
                    read_timeout=ctx.read_timeout,
                    resolver=resolver,
                    transport=http_transport,
                ) as client:
                    for batch in batches:
                        payload: dict[str, Any] = {
                            "model": ctx.model_id,
                            "input": batch,
                            "task": task,
                        }
                        if profile.mrl_truncate_to is not None:
                            payload["dimensions"] = profile.mrl_truncate_to
                        response = await client.post(url, headers=headers, json=payload)
                        ensure_ok_response(
                            response,
                            provider_id=ctx.provider.id,
                            model_id=ctx.model_id,
                            treat_404_as_unavailable=True,
                        )
                        data = parse_json_response(
                            response, provider_id=ctx.provider.id, model_id=ctx.model_id
                        )
                        raw_items = data.get("data")
                        if not isinstance(raw_items, list) or len(raw_items) != len(batch):
                            raise ProviderCallError(
                                provider_id=ctx.provider.id,
                                model_id=ctx.model_id,
                                reason_code="invalid_response",
                                message="Jina embedding response count mismatch.",
                                retryable=True,
                                triggers_cooldown=False,
                            )
                        sorted_items = sorted(raw_items, key=lambda x: int(x["index"]))
                        for item in sorted_items:
                            raw_vec = item.get("embedding") if isinstance(item, dict) else None
                            if not isinstance(raw_vec, list):
                                raise ProviderCallError(
                                    provider_id=ctx.provider.id,
                                    model_id=ctx.model_id,
                                    reason_code="invalid_response",
                                    message="Jina embedding entry missing 'embedding'.",
                                    retryable=True,
                                    triggers_cooldown=False,
                                )
                            all_vectors.append(
                                truncate_and_normalize_vector(
                                    raw_vec,
                                    native_dims=profile.native_dims,
                                    target_dims=profile.indexed_dims,
                                    mrl_truncate_to=profile.mrl_truncate_to,
                                    normalization_mode=profile.normalization_mode,
                                    provider_id=ctx.provider.id,
                                    model_id=ctx.model_id,
                                )
                            )
                        usage = data.get("usage")
                        if isinstance(usage, dict):
                            total_tokens += max(
                                0,
                                int(usage.get("total_tokens") or usage.get("prompt_tokens") or 0),
                            )
            except (httpx.TimeoutException, httpx.HTTPError) as exc:
                raise _transport_error(
                    exc, provider_id=ctx.provider.id, model_id=ctx.model_id
                ) from exc

        return EmbeddingResponse(
            vectors=all_vectors,
            dimensions=profile.indexed_dims,
            provider_id=ctx.provider.id,
            model_id=ctx.model_id,
            space_key=profile.space_key,
            usage=TokenUsage(input_tokens=total_tokens, output_tokens=0),
            latency_ms=elapsed_ms(start),
        )

    async def rerank(
        self,
        ctx: AdapterCallContext,
        request: RerankRequest,
        *,
        api_key: str,
        http_transport: httpx.AsyncBaseTransport | None = None,
        resolver: HostResolver | None = None,
    ) -> RerankResponse:
        if not api_key.strip():
            raise ProviderCallError(
                provider_id=ctx.provider.id,
                model_id=ctx.model_id,
                reason_code="model_unavailable",
                message="Jina API key is not configured.",
                retryable=True,
                triggers_cooldown=False,
            )
        base_url = validate_adapter_base_url(ctx, settings=self._settings)
        url = f"{base_url}/rerank"
        headers = build_auth_headers(ctx.provider, api_key)
        payload: dict[str, Any] = {
            "model": ctx.model_id,
            "query": request.query,
            "documents": list(request.documents),
        }
        if request.top_n is not None:
            payload["top_n"] = request.top_n
        start = time.perf_counter()

        with registered_secret(api_key):
            try:
                async with create_ssrf_safe_client(
                    allow_private=self._settings.ALLOW_PRIVATE_CUSTOM_ENDPOINTS,
                    allow_http=self._settings.ALLOW_HTTP_CUSTOM_ENDPOINTS,
                    connect_timeout=ctx.connect_timeout,
                    read_timeout=ctx.read_timeout,
                    resolver=resolver,
                    transport=http_transport,
                ) as client:
                    response = await client.post(url, headers=headers, json=payload)
            except (httpx.TimeoutException, httpx.HTTPError) as exc:
                raise _transport_error(
                    exc, provider_id=ctx.provider.id, model_id=ctx.model_id
                ) from exc

        ensure_ok_response(
            response,
            provider_id=ctx.provider.id,
            model_id=ctx.model_id,
            treat_404_as_unavailable=True,
        )
        data = parse_json_response(response, provider_id=ctx.provider.id, model_id=ctx.model_id)
        results = _parse_rerank_results(
            data,
            doc_count=len(request.documents),
            provider_id=ctx.provider.id,
            model_id=ctx.model_id,
        )
        raw_usage = data.get("usage")
        usage = raw_usage if isinstance(raw_usage, dict) else {}
        input_tokens = max(0, int(usage.get("total_tokens") or usage.get("prompt_tokens") or 0))
        return RerankResponse(
            results=results,
            provider_id=ctx.provider.id,
            model_id=ctx.model_id,
            usage=TokenUsage(input_tokens=input_tokens, output_tokens=0),
            latency_ms=elapsed_ms(start),
            unavailable=False,
        )


class CohereRerankAdapter(RerankAdapter):
    """Cohere v2 Rerank adapter with clean graceful-unavailable signaling."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    async def rerank(
        self,
        ctx: AdapterCallContext,
        request: RerankRequest,
        *,
        api_key: str,
        http_transport: httpx.AsyncBaseTransport | None = None,
        resolver: HostResolver | None = None,
    ) -> RerankResponse:
        if not api_key.strip():
            raise ProviderCallError(
                provider_id=ctx.provider.id,
                model_id=ctx.model_id,
                reason_code="model_unavailable",
                message="Cohere API key is not configured.",
                retryable=True,
                triggers_cooldown=False,
            )
        base_url = validate_adapter_base_url(ctx, settings=self._settings)
        url = f"{base_url}/rerank"
        headers = build_auth_headers(ctx.provider, api_key)
        payload: dict[str, Any] = {
            "model": ctx.model_id,
            "query": request.query,
            "documents": list(request.documents),
        }
        if request.top_n is not None:
            payload["top_n"] = request.top_n
        start = time.perf_counter()

        with registered_secret(api_key):
            try:
                async with create_ssrf_safe_client(
                    allow_private=self._settings.ALLOW_PRIVATE_CUSTOM_ENDPOINTS,
                    allow_http=self._settings.ALLOW_HTTP_CUSTOM_ENDPOINTS,
                    connect_timeout=ctx.connect_timeout,
                    read_timeout=ctx.read_timeout,
                    resolver=resolver,
                    transport=http_transport,
                ) as client:
                    response = await client.post(url, headers=headers, json=payload)
            except (httpx.TimeoutException, httpx.HTTPError) as exc:
                raise _transport_error(
                    exc, provider_id=ctx.provider.id, model_id=ctx.model_id
                ) from exc

        ensure_ok_response(
            response,
            provider_id=ctx.provider.id,
            model_id=ctx.model_id,
            treat_404_as_unavailable=True,
        )
        data = parse_json_response(response, provider_id=ctx.provider.id, model_id=ctx.model_id)
        results = _parse_rerank_results(
            data,
            doc_count=len(request.documents),
            provider_id=ctx.provider.id,
            model_id=ctx.model_id,
        )
        raw_meta = data.get("meta")
        meta = raw_meta if isinstance(raw_meta, dict) else {}
        raw_tokens = meta.get("tokens")
        tokens_meta = raw_tokens if isinstance(raw_tokens, dict) else {}
        input_tokens = max(0, int(tokens_meta.get("input_tokens") or 0))
        return RerankResponse(
            results=results,
            provider_id=ctx.provider.id,
            model_id=ctx.model_id,
            usage=TokenUsage(input_tokens=input_tokens, output_tokens=0),
            latency_ms=elapsed_ms(start),
            unavailable=False,
        )
