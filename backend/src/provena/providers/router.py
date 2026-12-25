from __future__ import annotations

import asyncio
import inspect
import json
import math
import random
import threading
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING, Any

import structlog
import tiktoken
from pydantic import SecretStr
from sqlalchemy import or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from provena.core.errors import AllProvidersRateLimitedError, SSRFBlockedError
from provena.core.logging import redact_text, registered_secret
from provena.core.security import (
    ByokKeyring,
    CredentialDecryptionError,
    CredentialOwner,
    zero_bytearray,
)
from provena.db.models.provider import (
    FallbackPriority,
    ProviderCooldown,
    ProviderCredential,
    ProviderUsageEvent,
    RoutingConfig,
)
from provena.providers.adapters import build_default_adapter_registry
from provena.providers.adapters.base import (
    DEFAULT_IMAGE_TOKEN_ESTIMATE,
    AdapterCallContext,
    AdapterCapabilities,
    ChatAdapter,
    ChatRequest,
    ChatResponse,
    EmbeddingAdapter,
    EmbeddingRequest,
    EmbeddingResponse,
    FailoverEvent,
    FailoverReasonCode,
    ProviderCallError,
    RerankAdapter,
    RerankRequest,
    RerankResponse,
    StreamChunk,
    TokenUsage,
)
from provena.providers.credentials import owner_from_principal

if TYPE_CHECKING:
    from collections.abc import AsyncIterator
    from uuid import UUID

    import httpx
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from provena.auth.service import Principal
    from provena.core.config import ModelRef, ProviderConfig, Settings
    from provena.core.http_client import HostResolver
    from provena.providers.catalog import CatalogService

logger = structlog.get_logger("provena.providers.router")

FailoverCallback = Callable[[FailoverEvent], Awaitable[None] | None]
ClockFn = Callable[[], datetime]

_ZERO_USD = Decimal("0.000000")
_MAX_JITTER_RATIO = 0.5
_MSG_OVERHEAD_TOKENS = 4

_ROLE_DB_FALLBACK_GROUP: dict[str, str] = {
    "vision_parser": "vision",
    "fast_router": "llm",
    "final_synthesizer": "llm",
    "eval_judge": "llm",
    "embedding": "embedding",
    "reranker": "reranker",
}
_ROLE_CATALOG_FALLBACK_GROUP: dict[str, str] = {
    "vision_parser": "vision",
    "fast_router": "fast",
    "final_synthesizer": "llm",
    "eval_judge": "llm",
    "embedding": "embedding",
    "reranker": "reranker",
}

_tiktoken_lock = threading.Lock()
_tiktoken_encoding: Any | None = None
_tiktoken_failed = False


def _get_tiktoken_encoding() -> Any | None:
    global _tiktoken_encoding, _tiktoken_failed  # noqa: PLW0603 — process-level lazy cache
    with _tiktoken_lock:
        if _tiktoken_encoding is not None:
            return _tiktoken_encoding
        if _tiktoken_failed:
            return None
        try:
            _tiktoken_encoding = tiktoken.get_encoding("cl100k_base")
        except Exception:  # noqa: BLE001 — fail gracefully in air-gapped/offline containers
            _tiktoken_failed = True
            return None
        return _tiktoken_encoding


def estimate_text_tokens_sync(text: str) -> int:
    """Estimate token count using tiktoken, falling back to ceil(len / 3) when offline."""
    if not text:
        return 0
    encoding = _get_tiktoken_encoding()
    if encoding is not None:
        try:
            return len(encoding.encode(text, disallowed_special=()))
        except Exception:  # noqa: BLE001 — fallback keeps TPM gating fail-safe
            logger.debug("tiktoken_encode_failed_using_fallback")
    return max(1, math.ceil(len(text) / 3))


def _estimate_chat_base_tokens_sync(request: ChatRequest) -> int:
    total = 0
    for msg in request.messages:
        total += _MSG_OVERHEAD_TOKENS
        total += estimate_text_tokens_sync(msg.content)
        for tc in msg.tool_calls:
            total += estimate_text_tokens_sync(tc.name)
            total += estimate_text_tokens_sync(json.dumps(tc.arguments, ensure_ascii=False))
    for tool in request.tools:
        total += estimate_text_tokens_sync(tool.name)
        total += estimate_text_tokens_sync(tool.description)
        total += estimate_text_tokens_sync(json.dumps(tool.parameters_schema, ensure_ascii=False))
    return total


async def estimate_chat_base_tokens_async(request: ChatRequest) -> int:
    """Estimate non-image prompt tokens off the event loop via asyncio.to_thread."""
    return await asyncio.to_thread(_estimate_chat_base_tokens_sync, request)


async def estimate_chat_tokens_async(
    request: ChatRequest,
    *,
    image_token_estimate: int | None = None,
) -> int:
    """Estimate total input tokens (text + tools + images) off the event loop."""
    base = await estimate_chat_base_tokens_async(request)
    per_image = (
        image_token_estimate if image_token_estimate is not None else DEFAULT_IMAGE_TOKEN_ESTIMATE
    )
    return base + (request.image_count * per_image)


def compute_cooldown_seconds(
    failure_count: int,
    *,
    base_cooldown_seconds: float,
    max_cooldown_seconds: float,
    retry_after_seconds: int | None = None,
    jitter_ratio: float = 0.0,
) -> float:
    """Compute bounded exponential backoff cooldown honoring upstream Retry-After."""
    exponent = max(0, failure_count - 1)
    computed = min(max_cooldown_seconds, base_cooldown_seconds * (2**exponent))
    if retry_after_seconds is not None and retry_after_seconds > 0:
        computed = min(max_cooldown_seconds, max(computed, float(retry_after_seconds)))
    if jitter_ratio > 0.0:
        # Non-security backoff jitter avoids synchronized retry herds.
        spread = computed * jitter_ratio * random.uniform(-1.0, 1.0)  # noqa: S311
        computed = max(base_cooldown_seconds, min(max_cooldown_seconds, computed + spread))
    return computed


def compute_estimated_cost_usd(  # noqa: PLR0913 — explicit pricing inputs
    catalog: CatalogService,
    provider_id: str,
    model_id: str,
    *,
    is_system_free_tier: bool,
    input_tokens: int,
    output_tokens: int,
) -> Decimal | None:
    """Return 0.000000 for system free tier; pricing_catalog lookup (or None) otherwise."""
    if is_system_free_tier:
        return _ZERO_USD
    return catalog.estimate_cost_usd(
        provider_id,
        model_id,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
    )


def _read_system_key(settings: Settings, provider: ProviderConfig) -> str | None:
    if not provider.supports_system_key or not provider.auth_env_var:
        return None
    raw = getattr(settings, provider.auth_env_var, None)
    if isinstance(raw, SecretStr):
        val = raw.get_secret_value().strip()
        return val or None
    if isinstance(raw, str):
        val = raw.strip()
        return val or None
    return None


def _read_system_account_id(settings: Settings, provider: ProviderConfig) -> str | None:
    if not provider.account_id_env_var:
        return None
    raw = getattr(settings, provider.account_id_env_var, None)
    if isinstance(raw, str) and raw.strip():
        return raw.strip()
    return None


def _owner_filter(model_cls: Any, owner: CredentialOwner) -> Any:
    if owner.owner_type == "user":
        return model_cls.owner_user_id == owner.owner_id
    return model_cls.owner_session_id == owner.owner_id


def _owner_scope_key(owner: CredentialOwner | None) -> str | None:
    if owner is None:
        return None
    return f"{owner.owner_type}:{owner.owner_id}"


@dataclass(frozen=True)
class _SavedEnvelope:
    encrypted_dek: bytes
    dek_nonce: bytes
    encrypted_secret: bytes
    secret_nonce: bytes
    kek_version: str
    custom_base_url: str | None
    data_collection_deny: bool


@dataclass(frozen=True)
class _CooldownSnapshot:
    failure_count: int
    cooldown_until: datetime | None
    last_error_code: str | None

    @property
    def needs_reset(self) -> bool:
        return (
            self.failure_count > 0
            or self.cooldown_until is not None
            or self.last_error_code is not None
        )


@dataclass(frozen=True)
class _RoutingState:
    credentials: dict[str, _SavedEnvelope]
    routing_overrides: dict[str, tuple[str, str]]
    fallback_overrides: dict[str, list[tuple[str, str, bool]]]
    cooldowns: dict[tuple[str, str, str], _CooldownSnapshot]


@dataclass(frozen=True)
class _ResolvedCandidate:
    provider: ProviderConfig
    model_id: str
    capabilities: AdapterCapabilities
    scope_key: str
    is_system_free_tier: bool
    base_url: str
    data_collection_deny: bool
    account_id: str | None
    byok_envelope: _SavedEnvelope | None
    byok_owner: CredentialOwner | None
    cooldown: _CooldownSnapshot | None

    @property
    def provider_id(self) -> str:
        return self.provider.id


@dataclass(frozen=True)
class _PendingFailover:
    from_provider: str
    from_model: str
    reason_code: FailoverReasonCode
    message: str


def _default_clock() -> datetime:
    return datetime.now(UTC)


async def _emit_failover(
    callback: FailoverCallback | None,
    pending: _PendingFailover,
    next_candidate: _ResolvedCandidate,
) -> None:
    if callback is None:
        return
    event = FailoverEvent(
        from_provider=pending.from_provider,
        to_provider=next_candidate.provider_id,
        reason_code=pending.reason_code,
        message=redact_text(
            f"{pending.from_provider} unavailable ({pending.reason_code}); "
            f"switched to {next_candidate.provider_id}."
        ),
        from_model=pending.from_model,
        to_model=next_candidate.model_id,
    )
    try:
        result = callback(event)
        if inspect.isawaitable(result):
            await result
    except asyncio.CancelledError:
        raise
    except Exception:  # noqa: BLE001 — toast delivery failure must never break failover
        logger.warning(
            "failover_callback_error",
            from_provider=pending.from_provider,
            to_provider=next_candidate.provider_id,
        )


def _check_chat_capability_skip(
    candidate: _ResolvedCandidate,
    request: ChatRequest,
) -> tuple[FailoverReasonCode, str] | None:
    caps = candidate.capabilities
    if request.needs_vision and not caps.supports_vision:
        return "model_unavailable", "Model does not support vision inputs."
    if (
        caps.max_images_per_request is not None
        and request.image_count > caps.max_images_per_request
    ):
        return "model_unavailable", "Request exceeds model image count limit."
    if request.needs_tools and not caps.supports_tools:
        return "model_unavailable", "Model does not support tool calls."
    if request.needs_structured_output and not caps.supports_structured_output:
        return "model_unavailable", "Model does not support structured output."
    return None


def _check_token_budget_skip(
    candidate: _ResolvedCandidate,
    *,
    base_prompt_tokens: int,
    request: ChatRequest,
) -> tuple[FailoverReasonCode, str] | None:
    caps = candidate.capabilities
    per_image = (
        caps.image_token_estimate
        if caps.image_token_estimate is not None
        else DEFAULT_IMAGE_TOKEN_ESTIMATE
    )
    required_tokens = (
        base_prompt_tokens + (request.image_count * per_image) + request.max_output_tokens
    )
    if caps.max_request_tokens is not None and required_tokens > caps.max_request_tokens:
        return (
            "token_budget_exceeded",
            (
                f"Estimated {required_tokens} tokens exceeds max_request_tokens "
                f"({caps.max_request_tokens})."
            ),
        )
    if caps.tpm_limit is not None and required_tokens > caps.tpm_limit:
        return (
            "token_budget_exceeded",
            f"Estimated {required_tokens} tokens exceeds tpm_limit ({caps.tpm_limit}).",
        )
    return None


class ModelRouter:
    """Provider-agnostic router with token-budget gating, DB cooldown breaker, and BYOK hygiene."""

    def __init__(  # noqa: PLR0913 — explicit injectable dependencies
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        settings: Settings,
        catalog: CatalogService,
        keyring: ByokKeyring,
        adapter_registry: dict[str, Any] | None = None,
        http_transport: httpx.AsyncBaseTransport | None = None,
        resolver: HostResolver | None = None,
        clock: ClockFn = _default_clock,
        base_cooldown_seconds: float = 15.0,
        max_cooldown_seconds: float = 300.0,
        jitter_ratio: float = 0.0,
    ) -> None:
        if not math.isfinite(base_cooldown_seconds) or base_cooldown_seconds <= 0:
            msg = "base_cooldown_seconds must be a positive finite number."
            raise ValueError(msg)
        if not math.isfinite(max_cooldown_seconds) or max_cooldown_seconds < base_cooldown_seconds:
            msg = "max_cooldown_seconds must be >= base_cooldown_seconds."
            raise ValueError(msg)
        if not math.isfinite(jitter_ratio) or not (0.0 <= jitter_ratio <= _MAX_JITTER_RATIO):
            msg = f"jitter_ratio must satisfy 0.0 <= jitter_ratio <= {_MAX_JITTER_RATIO}."
            raise ValueError(msg)

        self._session_factory = session_factory
        self._settings = settings
        self._catalog = catalog
        self._keyring = keyring
        self._adapters = (
            adapter_registry
            if adapter_registry is not None
            else build_default_adapter_registry(settings)
        )
        self._http_transport = http_transport
        self._resolver = resolver
        self._clock = clock
        self._base_cooldown_seconds = base_cooldown_seconds
        self._max_cooldown_seconds = max_cooldown_seconds
        self._jitter_ratio = jitter_ratio

    async def _load_routing_state(self, owner: CredentialOwner | None) -> _RoutingState:
        credentials: dict[str, _SavedEnvelope] = {}
        routing_overrides: dict[str, tuple[str, str]] = {}
        fallback_overrides: dict[str, list[tuple[str, str, bool]]] = {}
        scopes = ["system"]
        caller_scope = _owner_scope_key(owner)
        if caller_scope is not None:
            scopes.append(caller_scope)

        # Short-lived read transaction — always closed BEFORE any decryption or outbound HTTP.
        async with self._session_factory() as session:
            if owner is not None:
                cred_rows = (
                    (
                        await session.execute(
                            select(ProviderCredential).where(
                                _owner_filter(ProviderCredential, owner),
                                ProviderCredential.is_active.is_(True),
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                for row in cred_rows:
                    credentials[row.provider_id] = _SavedEnvelope(
                        encrypted_dek=row.encrypted_dek,
                        dek_nonce=row.dek_nonce,
                        encrypted_secret=row.encrypted_secret,
                        secret_nonce=row.secret_nonce,
                        kek_version=row.kek_version,
                        custom_base_url=row.custom_base_url,
                        data_collection_deny=row.data_collection_deny,
                    )

                route_rows = (
                    (
                        await session.execute(
                            select(RoutingConfig).where(_owner_filter(RoutingConfig, owner))
                        )
                    )
                    .scalars()
                    .all()
                )
                for rr in route_rows:
                    routing_overrides[rr.role] = (rr.provider_id, rr.model_id)

                fb_rows = (
                    (
                        await session.execute(
                            select(FallbackPriority)
                            .where(_owner_filter(FallbackPriority, owner))
                            .order_by(
                                FallbackPriority.role_group.asc(),
                                FallbackPriority.priority_order.asc(),
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                for fb in fb_rows:
                    fallback_overrides.setdefault(fb.role_group, []).append(
                        (fb.provider_id, fb.model_id, fb.is_enabled)
                    )

            cd_rows = (
                (
                    await session.execute(
                        select(ProviderCooldown).where(
                            ProviderCooldown.scope_key.in_(scopes),
                            or_(
                                ProviderCooldown.failure_count > 0,
                                ProviderCooldown.cooldown_until.is_not(None),
                                ProviderCooldown.last_error_code.is_not(None),
                            ),
                        )
                    )
                )
                .scalars()
                .all()
            )
            cooldowns = {
                (cd.provider_id, cd.model_id, cd.scope_key): _CooldownSnapshot(
                    failure_count=cd.failure_count,
                    cooldown_until=cd.cooldown_until,
                    last_error_code=cd.last_error_code,
                )
                for cd in cd_rows
            }

        return _RoutingState(
            credentials=credentials,
            routing_overrides=routing_overrides,
            fallback_overrides=fallback_overrides,
            cooldowns=cooldowns,
        )

    def _build_candidate(
        self,
        provider_id: str,
        model_id: str,
        *,
        owner: CredentialOwner | None,
        state: _RoutingState,
        strict_byok_only: bool = False,
    ) -> _ResolvedCandidate | None:
        provider = self._catalog.get_provider(provider_id)
        if provider is None:
            return None
        model = self._catalog.get_model(provider.id, model_id)
        if model is not None and not model.enabled:
            return None
        caps = (
            AdapterCapabilities.from_model_config(model)
            if model is not None
            else AdapterCapabilities.fallback_for_provider(provider)
        )

        env = state.credentials.get(provider.id)
        if env is not None and owner is not None:
            scope_key = f"{owner.owner_type}:{owner.owner_id}"
            base_url = (
                env.custom_base_url
                if provider.requires_custom_base_url and env.custom_base_url
                else (provider.base_url or "")
            )
            if not base_url:
                return None
            deny = bool(env.data_collection_deny) or (
                provider.supports_data_collection_deny
                and self._settings.OPENROUTER_DATA_COLLECTION_DENY
            )
            return _ResolvedCandidate(
                provider=provider,
                model_id=model_id,
                capabilities=caps,
                scope_key=scope_key,
                is_system_free_tier=False,
                base_url=base_url,
                data_collection_deny=deny,
                account_id=_read_system_account_id(self._settings, provider),
                byok_envelope=env,
                byok_owner=owner,
                cooldown=state.cooldowns.get((provider.id, model_id, scope_key)),
            )

        sys_key = None if strict_byok_only else _read_system_key(self._settings, provider)
        if sys_key is None or not provider.base_url:
            return None
        deny = (
            provider.supports_data_collection_deny
            and self._settings.OPENROUTER_DATA_COLLECTION_DENY
        )
        return _ResolvedCandidate(
            provider=provider,
            model_id=model_id,
            capabilities=caps,
            scope_key="system",
            is_system_free_tier=True,
            base_url=provider.base_url,
            data_collection_deny=deny,
            account_id=_read_system_account_id(self._settings, provider),
            byok_envelope=None,
            byok_owner=None,
            cooldown=state.cooldowns.get((provider.id, model_id, "system")),
        )

    def _resolve_candidate_refs(
        self,
        *,
        role: str,
        override: ModelRef | None,
        state: _RoutingState,
    ) -> list[tuple[str, str]]:
        refs: list[tuple[str, str]] = []
        if override is not None:
            refs.append((override.provider_id, override.model_id))

        routing_override = state.routing_overrides.get(role)
        if routing_override is not None:
            refs.append(routing_override)

        db_group = _ROLE_DB_FALLBACK_GROUP.get(role, "llm")
        user_fallbacks = state.fallback_overrides.get(db_group)
        if user_fallbacks is not None:
            for pid, mid, is_enabled in user_fallbacks:
                if is_enabled:
                    refs.append((pid, mid))
        else:
            default_ref = self._catalog.provider_catalog.default_routing.get(role)
            if default_ref is not None and routing_override is None:
                refs.append((default_ref.provider_id, default_ref.model_id))
            catalog_group = _ROLE_CATALOG_FALLBACK_GROUP.get(role, "llm")
            refs.extend(
                (ref.provider_id, ref.model_id)
                for ref in self._catalog.provider_catalog.default_fallbacks.get(catalog_group, ())
            )
        return refs

    def _resolve_candidates(
        self,
        *,
        role: str,
        owner: CredentialOwner | None,
        override: ModelRef | None,
        state: _RoutingState,
        strict_byok_only: bool = False,
    ) -> list[_ResolvedCandidate]:
        refs = self._resolve_candidate_refs(role=role, override=override, state=state)
        resolved: list[_ResolvedCandidate] = []
        seen: set[tuple[str, str, str]] = set()
        for pid, mid in refs:
            cand = self._build_candidate(
                pid,
                mid,
                owner=owner,
                state=state,
                strict_byok_only=strict_byok_only,
            )
            if cand is None:
                continue
            dedup_key = (cand.provider_id, cand.model_id, cand.scope_key)
            if dedup_key in seen:
                continue
            seen.add(dedup_key)
            resolved.append(cand)
        return resolved

    def _acquire_key(self, candidate: _ResolvedCandidate) -> tuple[str, bytearray | None] | None:
        if candidate.byok_envelope is not None and candidate.byok_owner is not None:
            env = candidate.byok_envelope
            try:
                plain_buf = self._keyring.decrypt_api_key_bytes(
                    encrypted_dek=env.encrypted_dek,
                    dek_nonce=env.dek_nonce,
                    encrypted_secret=env.encrypted_secret,
                    secret_nonce=env.secret_nonce,
                    owner_type=candidate.byok_owner.owner_type,
                    owner_id=candidate.byok_owner.owner_id,
                    provider_id=candidate.provider_id,
                    kek_version=env.kek_version,
                )
            except CredentialDecryptionError:
                logger.warning(
                    "credential_decryption_failed",
                    provider_id=candidate.provider_id,
                    scope_key=candidate.scope_key,
                )
                return None
            try:
                return plain_buf.decode("utf-8"), plain_buf
            except UnicodeDecodeError:
                zero_bytearray(plain_buf)
                return None

        sys_key = _read_system_key(self._settings, candidate.provider)
        if not sys_key:
            return None
        return sys_key, None

    def _build_ctx(self, candidate: _ResolvedCandidate) -> AdapterCallContext:
        return AdapterCallContext(
            provider=candidate.provider,
            model_id=candidate.model_id,
            capabilities=candidate.capabilities,
            base_url=candidate.base_url,
            data_collection_deny=candidate.data_collection_deny,
            account_id=candidate.account_id,
        )

    def _owner_event_columns(self, owner: CredentialOwner | None) -> dict[str, UUID | None]:
        if owner is None:
            return {"owner_user_id": None, "owner_session_id": None}
        if owner.owner_type == "user":
            return {"owner_user_id": owner.owner_id, "owner_session_id": None}
        return {"owner_user_id": None, "owner_session_id": owner.owner_id}

    async def _record_usage_event(  # noqa: PLR0913 — explicit usage telemetry columns
        self,
        *,
        candidate: _ResolvedCandidate,
        owner: CredentialOwner | None,
        workspace_id: UUID | None,
        role: str,
        status: str,
        is_failover: bool,
        input_tokens: int,
        output_tokens: int,
        estimated_cost_usd: Decimal | None,
        latency_ms: int,
        error_code: str | None,
    ) -> None:
        owner_cols = self._owner_event_columns(owner)
        now = self._clock()
        async with self._session_factory() as session, session.begin():
            session.add(
                ProviderUsageEvent(
                    owner_user_id=owner_cols["owner_user_id"],
                    owner_session_id=owner_cols["owner_session_id"],
                    workspace_id=workspace_id,
                    provider_id=candidate.provider_id,
                    model_id=candidate.model_id,
                    role=role,
                    is_system_free_tier=candidate.is_system_free_tier,
                    status=status,
                    is_failover=is_failover,
                    input_tokens=max(0, input_tokens),
                    output_tokens=max(0, output_tokens),
                    estimated_cost_usd=estimated_cost_usd,
                    latency_ms=max(0, latency_ms),
                    error_code=error_code,
                    created_at=now,
                )
            )

    async def _record_success(  # noqa: PLR0913 — explicit success telemetry
        self,
        *,
        candidate: _ResolvedCandidate,
        owner: CredentialOwner | None,
        workspace_id: UUID | None,
        role: str,
        is_failover: bool,
        usage: TokenUsage,
        latency_ms: int,
        cost_usd: Decimal | None,
    ) -> None:
        now = self._clock()
        owner_cols = self._owner_event_columns(owner)
        async with self._session_factory() as session, session.begin():
            # Avoid unnecessary cooldown writes on happy path (only reset on half-open recovery).
            if candidate.cooldown is not None and candidate.cooldown.needs_reset:
                await session.execute(
                    update(ProviderCooldown)
                    .where(
                        ProviderCooldown.provider_id == candidate.provider_id,
                        ProviderCooldown.model_id == candidate.model_id,
                        ProviderCooldown.scope_key == candidate.scope_key,
                    )
                    .values(
                        failure_count=0,
                        cooldown_until=None,
                        last_error_code=None,
                        updated_at=now,
                    )
                )
            session.add(
                ProviderUsageEvent(
                    owner_user_id=owner_cols["owner_user_id"],
                    owner_session_id=owner_cols["owner_session_id"],
                    workspace_id=workspace_id,
                    provider_id=candidate.provider_id,
                    model_id=candidate.model_id,
                    role=role,
                    is_system_free_tier=candidate.is_system_free_tier,
                    status="ok",
                    is_failover=is_failover,
                    input_tokens=max(0, usage.input_tokens),
                    output_tokens=max(0, usage.output_tokens),
                    estimated_cost_usd=cost_usd,
                    latency_ms=max(0, latency_ms),
                    error_code=None,
                    created_at=now,
                )
            )

    async def _record_failure(
        self,
        *,
        candidate: _ResolvedCandidate,
        owner: CredentialOwner | None,
        workspace_id: UUID | None,
        role: str,
        exc: ProviderCallError,
    ) -> datetime | None:
        now = self._clock()
        owner_cols = self._owner_event_columns(owner)
        cooldown_until: datetime | None = None
        usage_status = (
            "rate_limited" if exc.reason_code in {"rate_limited", "quota_exhausted"} else "error"
        )

        async with self._session_factory() as session, session.begin():
            if exc.triggers_cooldown:
                prev_failures = candidate.cooldown.failure_count if candidate.cooldown else 0
                projected_failures = prev_failures + 1
                cooldown_s = compute_cooldown_seconds(
                    projected_failures,
                    base_cooldown_seconds=self._base_cooldown_seconds,
                    max_cooldown_seconds=self._max_cooldown_seconds,
                    retry_after_seconds=exc.retry_after_seconds,
                    jitter_ratio=self._jitter_ratio,
                )
                cooldown_until = now + timedelta(seconds=cooldown_s)
                stmt = pg_insert(ProviderCooldown).values(
                    provider_id=candidate.provider_id,
                    model_id=candidate.model_id,
                    scope_key=candidate.scope_key,
                    failure_count=1,
                    cooldown_until=cooldown_until,
                    last_error_code=exc.reason_code,
                    updated_at=now,
                )
                stmt = stmt.on_conflict_do_update(
                    index_elements=["provider_id", "model_id", "scope_key"],
                    set_={
                        "failure_count": ProviderCooldown.failure_count + 1,
                        "cooldown_until": cooldown_until,
                        "last_error_code": exc.reason_code,
                        "updated_at": now,
                    },
                )
                await session.execute(stmt)

            session.add(
                ProviderUsageEvent(
                    owner_user_id=owner_cols["owner_user_id"],
                    owner_session_id=owner_cols["owner_session_id"],
                    workspace_id=workspace_id,
                    provider_id=candidate.provider_id,
                    model_id=candidate.model_id,
                    role=role,
                    is_system_free_tier=candidate.is_system_free_tier,
                    status=usage_status,
                    is_failover=True,
                    input_tokens=0,
                    output_tokens=0,
                    estimated_cost_usd=None,
                    latency_ms=0,
                    error_code=exc.reason_code,
                    created_at=now,
                )
            )
        return cooldown_until

    def _raise_exhausted(
        self,
        *,
        cooling_untils: list[datetime],
        attempted_count: int,
        cooldown_count: int,
        skipped_budget_count: int,
    ) -> AllProvidersRateLimitedError:
        now = self._clock()
        if cooling_untils:
            earliest = min(cooling_untils)
            retry_after = max(1, math.ceil((earliest - now).total_seconds()))
        else:
            retry_after = max(1, math.ceil(self._base_cooldown_seconds))
        return AllProvidersRateLimitedError(
            retry_after_seconds=retry_after,
            details={
                "attempted_count": attempted_count,
                "cooldown_count": cooldown_count,
                "skipped_budget_count": skipped_budget_count,
            },
        )

    def _get_adapter(self, candidate: _ResolvedCandidate, protocol: type[Any]) -> Any | None:
        adapter = self._adapters.get(candidate.provider.adapter_kind)
        if adapter is None or not isinstance(adapter, protocol):
            return None
        return adapter

    async def chat(  # noqa: C901, PLR0912, PLR0913, PLR0915 — gate/breaker orchestration
        self,
        request: ChatRequest,
        *,
        role: str = "final_synthesizer",
        principal: Principal | None = None,
        workspace_id: UUID | None = None,
        override: ModelRef | None = None,
        on_failover: FailoverCallback | None = None,
        strict_byok_only: bool = False,
    ) -> ChatResponse:
        owner = owner_from_principal(principal) if principal is not None else None
        state = await self._load_routing_state(owner)
        candidates = self._resolve_candidates(
            role=role,
            owner=owner,
            override=override,
            state=state,
            strict_byok_only=strict_byok_only,
        )
        base_prompt_tokens = await estimate_chat_base_tokens_async(request)
        now = self._clock()

        cooling_untils: list[datetime] = []
        pending_failover: _PendingFailover | None = None
        had_failover = False
        attempted = 0
        cooldown_skips = 0
        budget_skips = 0

        for cand in candidates:
            adapter = self._get_adapter(cand, ChatAdapter)
            if adapter is None:
                continue

            cap_skip = _check_chat_capability_skip(cand, request)
            if cap_skip is not None:
                reason, msg = cap_skip
                await self._record_usage_event(
                    candidate=cand,
                    owner=owner,
                    workspace_id=workspace_id,
                    role=role,
                    status="failover_skipped",
                    is_failover=True,
                    input_tokens=0,
                    output_tokens=0,
                    estimated_cost_usd=None,
                    latency_ms=0,
                    error_code=reason,
                )
                pending_failover = _PendingFailover(cand.provider_id, cand.model_id, reason, msg)
                had_failover = True
                continue

            tok_skip = _check_token_budget_skip(
                cand, base_prompt_tokens=base_prompt_tokens, request=request
            )
            if tok_skip is not None:
                reason, msg = tok_skip
                budget_skips += 1
                await self._record_usage_event(
                    candidate=cand,
                    owner=owner,
                    workspace_id=workspace_id,
                    role=role,
                    status="failover_skipped",
                    is_failover=True,
                    input_tokens=0,
                    output_tokens=0,
                    estimated_cost_usd=None,
                    latency_ms=0,
                    error_code=reason,
                )
                pending_failover = _PendingFailover(cand.provider_id, cand.model_id, reason, msg)
                had_failover = True
                continue

            if (
                cand.cooldown is not None
                and cand.cooldown.cooldown_until is not None
                and cand.cooldown.cooldown_until > now
            ):
                cooldown_skips += 1
                cooling_untils.append(cand.cooldown.cooldown_until)
                await self._record_usage_event(
                    candidate=cand,
                    owner=owner,
                    workspace_id=workspace_id,
                    role=role,
                    status="failover_skipped",
                    is_failover=True,
                    input_tokens=0,
                    output_tokens=0,
                    estimated_cost_usd=None,
                    latency_ms=0,
                    error_code="cooldown_skip",
                )
                pending_failover = _PendingFailover(
                    cand.provider_id,
                    cand.model_id,
                    "cooldown_skip",
                    "Candidate skipped due to active cooldown.",
                )
                had_failover = True
                continue

            acquired = self._acquire_key(cand)
            if acquired is None:
                pending_failover = _PendingFailover(
                    cand.provider_id,
                    cand.model_id,
                    "provider_auth_failed",
                    "Stored credential could not be decrypted.",
                )
                had_failover = True
                continue

            api_key, plain_buf = acquired
            try:
                if pending_failover is not None:
                    await _emit_failover(on_failover, pending_failover, cand)
                    pending_failover = None
                attempted += 1
                with registered_secret(api_key):
                    response: ChatResponse = await adapter.chat(
                        self._build_ctx(cand),
                        request,
                        api_key=api_key,
                        http_transport=self._http_transport,
                        resolver=self._resolver,
                    )
            except (SSRFBlockedError, asyncio.CancelledError):
                raise
            except ProviderCallError as exc:
                if not exc.retryable:
                    await self._record_failure(
                        candidate=cand,
                        owner=owner,
                        workspace_id=workspace_id,
                        role=role,
                        exc=exc,
                    )
                    raise
                cd_until = await self._record_failure(
                    candidate=cand,
                    owner=owner,
                    workspace_id=workspace_id,
                    role=role,
                    exc=exc,
                )
                if cd_until is not None:
                    cooling_untils.append(cd_until)
                pending_failover = _PendingFailover(
                    cand.provider_id, cand.model_id, exc.reason_code, exc.message
                )
                had_failover = True
                continue
            finally:
                if plain_buf is not None:
                    zero_bytearray(plain_buf)
                api_key = ""

            cost_usd = compute_estimated_cost_usd(
                self._catalog,
                cand.provider_id,
                cand.model_id,
                is_system_free_tier=cand.is_system_free_tier,
                input_tokens=response.usage.input_tokens,
                output_tokens=response.usage.output_tokens,
            )
            await self._record_success(
                candidate=cand,
                owner=owner,
                workspace_id=workspace_id,
                role=role,
                is_failover=had_failover,
                usage=response.usage,
                latency_ms=response.latency_ms,
                cost_usd=cost_usd,
            )
            return ChatResponse(
                text=response.text,
                provider_id=response.provider_id,
                model_id=response.model_id,
                usage=response.usage,
                finish_reason=response.finish_reason,
                tool_calls=response.tool_calls,
                thought_signature=response.thought_signature,
                parsed_json=response.parsed_json,
                latency_ms=response.latency_ms,
                estimated_cost_usd=cost_usd,
                raw_metadata=response.raw_metadata,
            )

        raise self._raise_exhausted(
            cooling_untils=cooling_untils,
            attempted_count=attempted,
            cooldown_count=cooldown_skips,
            skipped_budget_count=budget_skips,
        )

    async def stream_chat(  # noqa: C901, PLR0912, PLR0913, PLR0915 — pre-first-chunk failover
        self,
        request: ChatRequest,
        *,
        role: str = "final_synthesizer",
        principal: Principal | None = None,
        workspace_id: UUID | None = None,
        override: ModelRef | None = None,
        on_failover: FailoverCallback | None = None,
        strict_byok_only: bool = False,
    ) -> AsyncIterator[StreamChunk]:
        owner = owner_from_principal(principal) if principal is not None else None
        state = await self._load_routing_state(owner)
        candidates = self._resolve_candidates(
            role=role,
            owner=owner,
            override=override,
            state=state,
            strict_byok_only=strict_byok_only,
        )
        base_prompt_tokens = await estimate_chat_base_tokens_async(request)
        now = self._clock()

        cooling_untils: list[datetime] = []
        pending_failover: _PendingFailover | None = None
        had_failover = False
        attempted = 0
        cooldown_skips = 0
        budget_skips = 0

        for cand in candidates:
            adapter = self._get_adapter(cand, ChatAdapter)
            if adapter is None:
                continue

            cap_skip = _check_chat_capability_skip(cand, request)
            if cap_skip is not None:
                reason, msg = cap_skip
                await self._record_usage_event(
                    candidate=cand,
                    owner=owner,
                    workspace_id=workspace_id,
                    role=role,
                    status="failover_skipped",
                    is_failover=True,
                    input_tokens=0,
                    output_tokens=0,
                    estimated_cost_usd=None,
                    latency_ms=0,
                    error_code=reason,
                )
                pending_failover = _PendingFailover(cand.provider_id, cand.model_id, reason, msg)
                had_failover = True
                continue

            tok_skip = _check_token_budget_skip(
                cand, base_prompt_tokens=base_prompt_tokens, request=request
            )
            if tok_skip is not None:
                reason, msg = tok_skip
                budget_skips += 1
                await self._record_usage_event(
                    candidate=cand,
                    owner=owner,
                    workspace_id=workspace_id,
                    role=role,
                    status="failover_skipped",
                    is_failover=True,
                    input_tokens=0,
                    output_tokens=0,
                    estimated_cost_usd=None,
                    latency_ms=0,
                    error_code=reason,
                )
                pending_failover = _PendingFailover(cand.provider_id, cand.model_id, reason, msg)
                had_failover = True
                continue

            if (
                cand.cooldown is not None
                and cand.cooldown.cooldown_until is not None
                and cand.cooldown.cooldown_until > now
            ):
                cooldown_skips += 1
                cooling_untils.append(cand.cooldown.cooldown_until)
                await self._record_usage_event(
                    candidate=cand,
                    owner=owner,
                    workspace_id=workspace_id,
                    role=role,
                    status="failover_skipped",
                    is_failover=True,
                    input_tokens=0,
                    output_tokens=0,
                    estimated_cost_usd=None,
                    latency_ms=0,
                    error_code="cooldown_skip",
                )
                pending_failover = _PendingFailover(
                    cand.provider_id,
                    cand.model_id,
                    "cooldown_skip",
                    "Candidate skipped due to active cooldown.",
                )
                had_failover = True
                continue

            acquired = self._acquire_key(cand)
            if acquired is None:
                pending_failover = _PendingFailover(
                    cand.provider_id,
                    cand.model_id,
                    "provider_auth_failed",
                    "Stored credential could not be decrypted.",
                )
                had_failover = True
                continue

            api_key, plain_buf = acquired
            yielded_any = False
            completed = False
            last_usage = TokenUsage()
            stream: AsyncIterator[StreamChunk] | None = None
            try:
                if pending_failover is not None:
                    await _emit_failover(on_failover, pending_failover, cand)
                    pending_failover = None
                attempted += 1
                with registered_secret(api_key):
                    stream = adapter.stream_chat(
                        self._build_ctx(cand),
                        request,
                        api_key=api_key,
                        http_transport=self._http_transport,
                        resolver=self._resolver,
                    )
                    async for chunk in stream:
                        if chunk.usage is not None:
                            last_usage = chunk.usage
                        yielded_any = True
                        yield chunk
                completed = True
            except (SSRFBlockedError, asyncio.CancelledError, GeneratorExit):
                raise
            except ProviderCallError as exc:
                cd_until = await self._record_failure(
                    candidate=cand,
                    owner=owner,
                    workspace_id=workspace_id,
                    role=role,
                    exc=exc,
                )
                if yielded_any or not exc.retryable:
                    raise
                if cd_until is not None:
                    cooling_untils.append(cd_until)
                pending_failover = _PendingFailover(
                    cand.provider_id, cand.model_id, exc.reason_code, exc.message
                )
                had_failover = True
                continue
            finally:
                if stream is not None and hasattr(stream, "aclose"):
                    await stream.aclose()
                if plain_buf is not None:
                    zero_bytearray(plain_buf)
                api_key = ""

            if completed:
                cost_usd = compute_estimated_cost_usd(
                    self._catalog,
                    cand.provider_id,
                    cand.model_id,
                    is_system_free_tier=cand.is_system_free_tier,
                    input_tokens=last_usage.input_tokens,
                    output_tokens=last_usage.output_tokens,
                )
                await self._record_success(
                    candidate=cand,
                    owner=owner,
                    workspace_id=workspace_id,
                    role=role,
                    is_failover=had_failover,
                    usage=last_usage,
                    latency_ms=0,
                    cost_usd=cost_usd,
                )
                return

        raise self._raise_exhausted(
            cooling_untils=cooling_untils,
            attempted_count=attempted,
            cooldown_count=cooldown_skips,
            skipped_budget_count=budget_skips,
        )

    async def embed(
        self,
        request: EmbeddingRequest,
        *,
        principal: Principal | None = None,
        workspace_id: UUID | None = None,
        on_failover: FailoverCallback | None = None,  # noqa: ARG002 — reserved same-space contract
        strict_byok_only: bool = False,
    ) -> EmbeddingResponse:
        """Execute embeddings STRICTLY within request.profile's space_key (zero cross-space mix)."""
        owner = owner_from_principal(principal) if principal is not None else None
        state = await self._load_routing_state(owner)
        cand = self._build_candidate(
            request.profile.provider_id,
            request.profile.model_id,
            owner=owner,
            state=state,
            strict_byok_only=strict_byok_only,
        )
        if cand is None:
            raise self._raise_exhausted(
                cooling_untils=[], attempted_count=0, cooldown_count=0, skipped_budget_count=0
            )
        adapter = self._get_adapter(cand, EmbeddingAdapter)
        if adapter is None:
            raise self._raise_exhausted(
                cooling_untils=[], attempted_count=0, cooldown_count=0, skipped_budget_count=0
            )

        now = self._clock()
        if (
            cand.cooldown is not None
            and cand.cooldown.cooldown_until is not None
            and cand.cooldown.cooldown_until > now
        ):
            await self._record_usage_event(
                candidate=cand,
                owner=owner,
                workspace_id=workspace_id,
                role="embedding",
                status="failover_skipped",
                is_failover=False,
                input_tokens=0,
                output_tokens=0,
                estimated_cost_usd=None,
                latency_ms=0,
                error_code="cooldown_skip",
            )
            raise self._raise_exhausted(
                cooling_untils=[cand.cooldown.cooldown_until],
                attempted_count=0,
                cooldown_count=1,
                skipped_budget_count=0,
            )

        acquired = self._acquire_key(cand)
        if acquired is None:
            raise self._raise_exhausted(
                cooling_untils=[], attempted_count=0, cooldown_count=0, skipped_budget_count=0
            )
        api_key, plain_buf = acquired
        try:
            with registered_secret(api_key):
                response: EmbeddingResponse = await adapter.embed(
                    self._build_ctx(cand),
                    request,
                    api_key=api_key,
                    http_transport=self._http_transport,
                    resolver=self._resolver,
                )
        except (SSRFBlockedError, asyncio.CancelledError):
            raise
        except ProviderCallError as exc:
            cd_until = await self._record_failure(
                candidate=cand,
                owner=owner,
                workspace_id=workspace_id,
                role="embedding",
                exc=exc,
            )
            if not exc.retryable:
                raise
            raise self._raise_exhausted(
                cooling_untils=[cd_until] if cd_until is not None else [],
                attempted_count=1,
                cooldown_count=0,
                skipped_budget_count=0,
            ) from exc
        finally:
            if plain_buf is not None:
                zero_bytearray(plain_buf)
            api_key = ""

        cost_usd = compute_estimated_cost_usd(
            self._catalog,
            cand.provider_id,
            cand.model_id,
            is_system_free_tier=cand.is_system_free_tier,
            input_tokens=response.usage.input_tokens,
            output_tokens=0,
        )
        await self._record_success(
            candidate=cand,
            owner=owner,
            workspace_id=workspace_id,
            role="embedding",
            is_failover=False,
            usage=response.usage,
            latency_ms=response.latency_ms,
            cost_usd=cost_usd,
        )
        return EmbeddingResponse(
            vectors=response.vectors,
            dimensions=response.dimensions,
            provider_id=response.provider_id,
            model_id=response.model_id,
            space_key=response.space_key,
            usage=response.usage,
            latency_ms=response.latency_ms,
            estimated_cost_usd=cost_usd,
        )

    async def rerank(  # noqa: PLR0913
        self,
        request: RerankRequest,
        *,
        principal: Principal | None = None,
        workspace_id: UUID | None = None,
        override: ModelRef | None = None,
        on_failover: FailoverCallback | None = None,
        strict_byok_only: bool = False,
    ) -> RerankResponse:
        """Run optional 2nd-stage reranking, returning unavailable=True cleanly when absent."""
        owner = owner_from_principal(principal) if principal is not None else None
        state = await self._load_routing_state(owner)
        candidates = self._resolve_candidates(
            role="reranker",
            owner=owner,
            override=override,
            state=state,
            strict_byok_only=strict_byok_only,
        )
        now = self._clock()
        pending_failover: _PendingFailover | None = None
        had_failover = False

        for cand in candidates:
            adapter = self._get_adapter(cand, RerankAdapter)
            if adapter is None:
                continue
            if (
                cand.cooldown is not None
                and cand.cooldown.cooldown_until is not None
                and cand.cooldown.cooldown_until > now
            ):
                pending_failover = _PendingFailover(
                    cand.provider_id,
                    cand.model_id,
                    "cooldown_skip",
                    "Reranker skipped due to active cooldown.",
                )
                had_failover = True
                continue
            acquired = self._acquire_key(cand)
            if acquired is None:
                pending_failover = _PendingFailover(
                    cand.provider_id,
                    cand.model_id,
                    "provider_auth_failed",
                    "Stored credential could not be decrypted.",
                )
                had_failover = True
                continue
            api_key, plain_buf = acquired
            try:
                if pending_failover is not None:
                    await _emit_failover(on_failover, pending_failover, cand)
                    pending_failover = None
                with registered_secret(api_key):
                    response: RerankResponse = await adapter.rerank(
                        self._build_ctx(cand),
                        request,
                        api_key=api_key,
                        http_transport=self._http_transport,
                        resolver=self._resolver,
                    )
            except (SSRFBlockedError, asyncio.CancelledError):
                raise
            except ProviderCallError as exc:
                await self._record_failure(
                    candidate=cand,
                    owner=owner,
                    workspace_id=workspace_id,
                    role="reranker",
                    exc=exc,
                )
                pending_failover = _PendingFailover(
                    cand.provider_id, cand.model_id, exc.reason_code, exc.message
                )
                had_failover = True
                continue
            finally:
                if plain_buf is not None:
                    zero_bytearray(plain_buf)
                api_key = ""

            cost_usd = compute_estimated_cost_usd(
                self._catalog,
                cand.provider_id,
                cand.model_id,
                is_system_free_tier=cand.is_system_free_tier,
                input_tokens=response.usage.input_tokens,
                output_tokens=0,
            )
            await self._record_success(
                candidate=cand,
                owner=owner,
                workspace_id=workspace_id,
                role="reranker",
                is_failover=had_failover,
                usage=response.usage,
                latency_ms=response.latency_ms,
                cost_usd=cost_usd,
            )
            return RerankResponse(
                results=response.results,
                provider_id=response.provider_id,
                model_id=response.model_id,
                usage=response.usage,
                latency_ms=response.latency_ms,
                estimated_cost_usd=cost_usd,
                unavailable=False,
            )

        return RerankResponse(results=[], provider_id=None, model_id=None, unavailable=True)


def create_model_router(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    catalog: CatalogService,
    keyring: ByokKeyring,
) -> ModelRouter:
    """Factory helper for wiring ModelRouter cleanly into lifespan or background workers."""
    return ModelRouter(
        session_factory=session_factory,
        settings=settings,
        catalog=catalog,
        keyring=keyring,
    )
