from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import TYPE_CHECKING, Any, Literal, Protocol, runtime_checkable

import httpx

from provena.core.http_client import validate_outbound_url
from provena.core.logging import redact_text
from provena.providers.credentials import validate_custom_base_url

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Mapping, Sequence
    from decimal import Decimal

    from provena.core.config import (
        EmbeddingProfileConfig,
        ModelConfig,
        NormalizationMode,
        PrivacyTier,
        ProviderConfig,
        Settings,
    )
    from provena.core.http_client import HostResolver

MAX_EMBED_BATCH_SIZE = 32
DEFAULT_IMAGE_TOKEN_ESTIMATE = 1024
MAX_RETRY_AFTER_SECONDS = 3600
_HTTP_OK_MIN = 200
_HTTP_OK_MAX = 300
_HTTP_BAD_REQUEST = 400
_HTTP_UNAUTHORIZED = 401
_HTTP_FORBIDDEN = 403
_HTTP_NOT_FOUND = 404
_HTTP_REQUEST_TIMEOUT = 408
_HTTP_UNPROCESSABLE = 422
_HTTP_RATE_LIMITED = 429
_HTTP_SERVER_ERR_MIN = 500
_HTTP_NOT_IMPLEMENTED = 501
_HTTP_GATEWAY_TIMEOUT = 504

# Exact 10 canonical failover reason codes frozen in contracts/sse-events.schema.json.
FAILOVER_REASON_CODES: tuple[str, ...] = (
    "rate_limited",
    "quota_exhausted",
    "timeout",
    "provider_5xx",
    "connection_error",
    "provider_auth_failed",
    "invalid_response",
    "token_budget_exceeded",
    "cooldown_skip",
    "model_unavailable",
)

FailoverReasonCode = Literal[
    "rate_limited",
    "quota_exhausted",
    "timeout",
    "provider_5xx",
    "connection_error",
    "provider_auth_failed",
    "invalid_response",
    "token_budget_exceeded",
    "cooldown_skip",
    "model_unavailable",
]

ChatRole = Literal["system", "user", "assistant", "tool"]
EmbeddingInputType = Literal["document", "query"]

MAX_EMBED_BATCH_SIZE = 32
_ALLOWED_IMAGE_MIME_TYPES: frozenset[str] = frozenset(
    {"image/png", "image/jpeg", "image/webp", "image/gif"}
)


@dataclass(frozen=True)
class AdapterCapabilities:
    """Model capability flags read strictly from external provider_catalog.json."""

    supports_vision: bool
    supports_tools: bool
    supports_structured_output: bool
    supports_thought_signature: bool
    thinking_param_mode: str
    max_request_tokens: int | None
    tpm_limit: int | None
    privacy_tier: PrivacyTier
    max_images_per_request: int | None = None
    image_token_estimate: int | None = None

    @classmethod
    def from_model_config(cls, model: ModelConfig) -> AdapterCapabilities:
        return cls(
            supports_vision=model.supports_vision,
            supports_tools=model.supports_tools,
            supports_structured_output=model.supports_structured_output,
            supports_thought_signature=model.supports_thought_signature,
            thinking_param_mode=model.thinking_param_mode,
            max_request_tokens=model.max_request_tokens,
            tpm_limit=model.tpm_limit,
            privacy_tier=model.privacy_tier,
            max_images_per_request=model.max_images_per_request,
            image_token_estimate=model.image_token_estimate,
        )

    @classmethod
    def fallback_for_provider(cls, provider: ProviderConfig) -> AdapterCapabilities:
        """Conservative defaults for user-supplied unlisted BYOK/custom model IDs."""
        return cls(
            supports_vision=True,
            supports_tools=True,
            supports_structured_output=True,
            supports_thought_signature=False,
            thinking_param_mode="none",
            max_request_tokens=None,
            tpm_limit=None,
            privacy_tier=provider.privacy_tier,
        )


@dataclass(frozen=True)
class FailoverEvent:
    """Structured failover notification aligned with sse-events.schema.json failover_toast."""

    from_provider: str
    to_provider: str
    reason_code: FailoverReasonCode
    message: str
    from_model: str | None = None
    to_model: str | None = None

    def to_sse_payload(self) -> dict[str, str]:
        """Serialize strictly the 4 schema-allowed keys (additionalProperties=false)."""
        return {
            "from_provider": self.from_provider,
            "to_provider": self.to_provider,
            "reason_code": self.reason_code,
            "message": redact_text(self.message),
        }


@dataclass(frozen=True)
class ImagePart:
    data: bytes
    mime_type: str

    def __post_init__(self) -> None:
        normalized = self.mime_type.strip().lower()
        if normalized not in _ALLOWED_IMAGE_MIME_TYPES:
            msg = f"Unsupported image MIME type: {self.mime_type!r}."
            raise ValueError(msg)
        if not self.data:
            msg = "ImagePart.data must not be empty."
            raise ValueError(msg)
        object.__setattr__(self, "mime_type", normalized)


@dataclass(frozen=True)
class ToolDefinition:
    name: str
    description: str
    parameters_schema: dict[str, Any]


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]
    thought_signature: str | None = None


@dataclass(frozen=True)
class ChatMessage:
    role: ChatRole
    content: str
    images: tuple[ImagePart, ...] = ()
    tool_calls: tuple[ToolCall, ...] = ()
    tool_call_id: str | None = None
    thought_signature: str | None = None


@dataclass(frozen=True)
class ChatRequest:
    messages: tuple[ChatMessage, ...]
    temperature: float | None = 0.0
    max_output_tokens: int = 1024
    response_format_json_schema: dict[str, Any] | None = None
    response_mime_json: bool = False
    tools: tuple[ToolDefinition, ...] = ()
    thinking_level: str | None = None
    thinking_budget_tokens: int | None = None
    stop: tuple[str, ...] = ()
    require_vision: bool = False
    require_tools: bool = False
    require_structured_output: bool = False

    def __post_init__(self) -> None:
        if not self.messages:
            msg = "ChatRequest.messages must not be empty."
            raise ValueError(msg)
        if isinstance(self.max_output_tokens, bool) or self.max_output_tokens <= 0:
            msg = "ChatRequest.max_output_tokens must be a positive integer."
            raise ValueError(msg)
        if self.thinking_budget_tokens is not None and (
            isinstance(self.thinking_budget_tokens, bool) or self.thinking_budget_tokens <= 0
        ):
            msg = "ChatRequest.thinking_budget_tokens must be a positive integer."
            raise ValueError(msg)

    @property
    def image_count(self) -> int:
        return sum(len(m.images) for m in self.messages)

    @property
    def has_images(self) -> bool:
        return self.image_count > 0

    @property
    def needs_vision(self) -> bool:
        return self.require_vision or self.has_images

    @property
    def needs_tools(self) -> bool:
        return self.require_tools or bool(self.tools)

    @property
    def needs_structured_output(self) -> bool:
        return self.require_structured_output or (self.response_format_json_schema is not None)


@dataclass(frozen=True)
class TokenUsage:
    input_tokens: int = 0
    output_tokens: int = 0


@dataclass(frozen=True)
class ChatResponse:
    text: str
    provider_id: str
    model_id: str
    usage: TokenUsage
    finish_reason: str | None = None
    tool_calls: tuple[ToolCall, ...] = ()
    thought_signature: str | None = None
    parsed_json: dict[str, Any] | list[Any] | None = None
    latency_ms: int = 0
    estimated_cost_usd: Decimal | None = None
    raw_metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class StreamChunk:
    delta_text: str = ""
    thought_signature: str | None = None
    tool_call_delta: ToolCall | None = None
    finish_reason: str | None = None
    usage: TokenUsage | None = None
    is_final: bool = False


@dataclass(frozen=True)
class EmbeddingRequest:
    texts: tuple[str, ...]
    profile: EmbeddingProfileConfig
    input_type: EmbeddingInputType = "document"

    def __post_init__(self) -> None:
        if not self.texts:
            msg = "EmbeddingRequest.texts must not be empty."
            raise ValueError(msg)


@dataclass(frozen=True)
class EmbeddingResponse:
    vectors: list[list[float]]
    dimensions: int
    provider_id: str
    model_id: str
    space_key: str
    usage: TokenUsage
    latency_ms: int = 0
    estimated_cost_usd: Decimal | None = None


@dataclass(frozen=True)
class RerankRequest:
    query: str
    documents: tuple[str, ...]
    top_n: int | None = None

    def __post_init__(self) -> None:
        if not self.query.strip():
            msg = "RerankRequest.query must not be empty."
            raise ValueError(msg)
        if not self.documents:
            msg = "RerankRequest.documents must not be empty."
            raise ValueError(msg)
        if self.top_n is not None and (isinstance(self.top_n, bool) or self.top_n <= 0):
            msg = "RerankRequest.top_n must be a positive integer."
            raise ValueError(msg)


@dataclass(frozen=True)
class RerankItem:
    index: int
    relevance_score: float


@dataclass(frozen=True)
class RerankResponse:
    results: list[RerankItem]
    provider_id: str | None
    model_id: str | None
    usage: TokenUsage = field(default_factory=TokenUsage)
    latency_ms: int = 0
    estimated_cost_usd: Decimal | None = None
    unavailable: bool = False


@dataclass(frozen=True)
class AdapterCallContext:
    """Secret-free per-call configuration passed from ModelRouter into adapters.

    API keys are passed strictly as ephemeral keyword arguments, never stored here.
    """

    provider: ProviderConfig
    model_id: str
    capabilities: AdapterCapabilities
    base_url: str
    data_collection_deny: bool = False
    account_id: str | None = None
    connect_timeout: float = 5.0
    read_timeout: float = 60.0


class ProviderCallError(Exception):
    """Normalized secret-redacted upstream provider failure."""

    def __init__(  # noqa: PLR0913 — explicit normalized error metadata
        self,
        *,
        provider_id: str,
        model_id: str,
        reason_code: FailoverReasonCode,
        message: str,
        status_code: int | None = None,
        retry_after_seconds: int | None = None,
        retryable: bool = True,
        triggers_cooldown: bool = True,
    ) -> None:
        safe_message = redact_text(message)
        super().__init__(safe_message)
        self.provider_id = provider_id
        self.model_id = model_id
        self.reason_code = reason_code
        self.message = safe_message
        self.status_code = status_code
        self.retry_after_seconds = retry_after_seconds
        self.retryable = retryable
        self.triggers_cooldown = triggers_cooldown


@runtime_checkable
class ChatAdapter(Protocol):
    async def chat(
        self,
        ctx: AdapterCallContext,
        request: ChatRequest,
        *,
        api_key: str,
        http_transport: httpx.AsyncBaseTransport | None = None,
        resolver: HostResolver | None = None,
    ) -> ChatResponse: ...

    def stream_chat(
        self,
        ctx: AdapterCallContext,
        request: ChatRequest,
        *,
        api_key: str,
        http_transport: httpx.AsyncBaseTransport | None = None,
        resolver: HostResolver | None = None,
    ) -> AsyncIterator[StreamChunk]: ...


@runtime_checkable
class EmbeddingAdapter(Protocol):
    async def embed(
        self,
        ctx: AdapterCallContext,
        request: EmbeddingRequest,
        *,
        api_key: str,
        http_transport: httpx.AsyncBaseTransport | None = None,
        resolver: HostResolver | None = None,
    ) -> EmbeddingResponse: ...


@runtime_checkable
class RerankAdapter(Protocol):
    async def rerank(
        self,
        ctx: AdapterCallContext,
        request: RerankRequest,
        *,
        api_key: str,
        http_transport: httpx.AsyncBaseTransport | None = None,
        resolver: HostResolver | None = None,
    ) -> RerankResponse: ...


def elapsed_ms(start_perf: float) -> int:
    return max(0, int((time.perf_counter() - start_perf) * 1000))


def validate_adapter_base_url(ctx: AdapterCallContext, *, settings: Settings) -> str:
    """Validate provider base URL against SSRF policy even when a mock transport is injected."""
    raw = ctx.base_url.strip()
    if not raw:
        msg = f"Base URL is not configured for provider '{ctx.provider.id}'."
        raise ProviderCallError(
            provider_id=ctx.provider.id,
            model_id=ctx.model_id,
            reason_code="model_unavailable",
            message=msg,
            retryable=True,
            triggers_cooldown=False,
        )
    if ctx.provider.requires_custom_base_url:
        return validate_custom_base_url(raw, settings=settings)
    parsed = validate_outbound_url(
        raw,
        allow_private=settings.ALLOW_PRIVATE_CUSTOM_ENDPOINTS,
        allow_http=settings.ALLOW_HTTP_CUSTOM_ENDPOINTS,
    )
    return str(parsed).rstrip("/")


def check_chat_request_capabilities(ctx: AdapterCallContext, request: ChatRequest) -> None:
    """Fail fast on direct adapter calls that exceed catalog-declared capabilities."""
    if request.has_images and not ctx.capabilities.supports_vision:
        raise ProviderCallError(
            provider_id=ctx.provider.id,
            model_id=ctx.model_id,
            reason_code="model_unavailable",
            message="Selected model does not support vision inputs.",
            retryable=True,
            triggers_cooldown=False,
        )
    if (
        ctx.capabilities.max_images_per_request is not None
        and request.image_count > ctx.capabilities.max_images_per_request
    ):
        raise ProviderCallError(
            provider_id=ctx.provider.id,
            model_id=ctx.model_id,
            reason_code="model_unavailable",
            message="Request exceeds model max_images_per_request limit.",
            retryable=True,
            triggers_cooldown=False,
        )


def parse_retry_after(
    headers: httpx.Headers | Mapping[str, str],
    *,
    now: datetime | None = None,
) -> int | None:
    """Parse integer/float seconds or RFC 9110 HTTP-date Retry-After, clamped to [0, 3600]."""
    raw: str | None = None
    if isinstance(headers, httpx.Headers):
        raw = headers.get("retry-after")
    else:
        for key, value in headers.items():
            if key.lower() == "retry-after":
                raw = value
                break
    if raw is None:
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    try:
        seconds = float(cleaned)
    except ValueError:
        try:
            target = parsedate_to_datetime(cleaned)
        except (TypeError, ValueError, IndexError):
            return None
        if target.tzinfo is None:
            target = target.replace(tzinfo=UTC)
        ref = now if now is not None else datetime.now(UTC)
        seconds = (target - ref).total_seconds()
    if not math.isfinite(seconds):
        return None
    return max(0, min(MAX_RETRY_AFTER_SECONDS, math.ceil(seconds)))


_HTTP_STATUS_RULES: tuple[tuple[frozenset[int], FailoverReasonCode, str, bool, bool], ...] = (
    (
        frozenset({_HTTP_RATE_LIMITED}),
        "rate_limited",
        "returned HTTP 429 rate limit.",
        True,
        True,
    ),
    (
        frozenset({_HTTP_UNAUTHORIZED, _HTTP_FORBIDDEN}),
        "provider_auth_failed",
        "rejected authentication",
        True,
        True,
    ),
    (
        frozenset({_HTTP_REQUEST_TIMEOUT, _HTTP_GATEWAY_TIMEOUT}),
        "timeout",
        "timed out",
        True,
        True,
    ),
    (
        frozenset({_HTTP_BAD_REQUEST, _HTTP_UNPROCESSABLE}),
        "invalid_response",
        "rejected the request",
        False,
        False,
    ),
)


def classify_http_status(
    provider_id: str,
    model_id: str,
    status_code: int,
    headers: httpx.Headers | Mapping[str, str],
    *,
    treat_404_as_unavailable: bool = False,
) -> ProviderCallError:
    """Map upstream HTTP errors without echoing response bodies or secret headers."""
    retry_after = parse_retry_after(headers)
    if status_code == _HTTP_NOT_IMPLEMENTED or (
        treat_404_as_unavailable and status_code == _HTTP_NOT_FOUND
    ):
        return ProviderCallError(
            provider_id=provider_id,
            model_id=model_id,
            reason_code="model_unavailable",
            message=f"Provider '{provider_id}' endpoint or model unavailable (HTTP {status_code}).",
            status_code=status_code,
            retryable=True,
            triggers_cooldown=True,
        )
    for codes, reason, desc, retryable, triggers_cd in _HTTP_STATUS_RULES:
        if status_code in codes:
            return ProviderCallError(
                provider_id=provider_id,
                model_id=model_id,
                reason_code=reason,
                message=f"Provider '{provider_id}' {desc} (HTTP {status_code}).",
                status_code=status_code,
                retry_after_seconds=retry_after if reason == "rate_limited" else None,
                retryable=retryable,
                triggers_cooldown=triggers_cd,
            )
    if status_code >= _HTTP_SERVER_ERR_MIN:
        return ProviderCallError(
            provider_id=provider_id,
            model_id=model_id,
            reason_code="provider_5xx",
            message=f"Provider '{provider_id}' returned server error HTTP {status_code}.",
            status_code=status_code,
            retry_after_seconds=retry_after,
            retryable=True,
            triggers_cooldown=True,
        )
    return ProviderCallError(
        provider_id=provider_id,
        model_id=model_id,
        reason_code="model_unavailable",
        message=f"Provider '{provider_id}' returned HTTP {status_code}.",
        status_code=status_code,
        retryable=True,
        triggers_cooldown=False,
    )


def ensure_ok_response(
    response: httpx.Response,
    *,
    provider_id: str,
    model_id: str,
    treat_404_as_unavailable: bool = False,
) -> None:
    if not (_HTTP_OK_MIN <= response.status_code < _HTTP_OK_MAX):
        raise classify_http_status(
            provider_id,
            model_id,
            response.status_code,
            response.headers,
            treat_404_as_unavailable=treat_404_as_unavailable,
        )


def parse_json_response(
    response: httpx.Response,
    *,
    provider_id: str,
    model_id: str,
) -> dict[str, Any]:
    try:
        parsed = response.json()
    except ValueError as exc:
        raise ProviderCallError(
            provider_id=provider_id,
            model_id=model_id,
            reason_code="invalid_response",
            message=f"Provider '{provider_id}' returned invalid JSON.",
            status_code=response.status_code,
            retryable=True,
            triggers_cooldown=False,
        ) from exc
    if not isinstance(parsed, dict):
        raise ProviderCallError(
            provider_id=provider_id,
            model_id=model_id,
            reason_code="invalid_response",
            message=f"Provider '{provider_id}' returned unexpected non-object JSON payload.",
            status_code=response.status_code,
            retryable=True,
            triggers_cooldown=False,
        )
    return parsed


def batch_items[ItemT](
    items: Sequence[ItemT],
    batch_size: int,
    *,
    max_batch_size: int = MAX_EMBED_BATCH_SIZE,
) -> list[list[ItemT]]:
    """Split a sequence into bounded batches clamped to [1, max_batch_size]."""
    if isinstance(batch_size, bool) or batch_size <= 0:
        msg = "batch_size must be a positive integer."
        raise ValueError(msg)
    if isinstance(max_batch_size, bool) or max_batch_size <= 0:
        msg = "max_batch_size must be a positive integer."
        raise ValueError(msg)
    effective = min(batch_size, max_batch_size)
    return [list(items[i : i + effective]) for i in range(0, len(items), effective)]


def _coerce_finite_floats(
    vector: Sequence[float],
    *,
    provider_id: str,
    model_id: str,
) -> list[float]:
    values: list[float] = []
    for raw in vector:
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            raise ProviderCallError(
                provider_id=provider_id,
                model_id=model_id,
                reason_code="invalid_response",
                message="Embedding vector contained a non-numeric element.",
                retryable=True,
                triggers_cooldown=False,
            )
        fval = float(raw)
        if not math.isfinite(fval):
            raise ProviderCallError(
                provider_id=provider_id,
                model_id=model_id,
                reason_code="invalid_response",
                message="Embedding vector contained a non-finite float value.",
                retryable=True,
                triggers_cooldown=False,
            )
        values.append(fval)
    return values


def truncate_and_normalize_vector(  # noqa: PLR0913 — explicit embedding profile contract
    vector: Sequence[float],
    *,
    native_dims: int,
    target_dims: int,
    mrl_truncate_to: int | None,
    normalization_mode: NormalizationMode,
    provider_id: str = "",
    model_id: str = "",
) -> list[float]:
    """Apply optional MRL truncation, strict dimension check, and conditional manual L2 norm.

    Manual L2 normalization runs ONLY when normalization_mode == 'l2_manual' AND the final
    vector length is strictly less than native_dims. Auto-normalized spaces are left untouched.
    """
    if target_dims <= 0 or native_dims <= 0:
        msg = "native_dims and target_dims must be positive integers."
        raise ValueError(msg)
    if mrl_truncate_to is not None and mrl_truncate_to != target_dims:
        raise ProviderCallError(
            provider_id=provider_id,
            model_id=model_id,
            reason_code="invalid_response",
            message=(
                f"MRL truncation dim {mrl_truncate_to} does not match indexed target "
                f"dim {target_dims}."
            ),
            retryable=False,
            triggers_cooldown=False,
        )

    values = _coerce_finite_floats(vector, provider_id=provider_id, model_id=model_id)
    if mrl_truncate_to is not None:
        if len(values) < mrl_truncate_to:
            raise ProviderCallError(
                provider_id=provider_id,
                model_id=model_id,
                reason_code="invalid_response",
                message=(
                    f"Embedding vector shorter than target dim ({len(values)} < {mrl_truncate_to})."
                ),
                retryable=True,
                triggers_cooldown=False,
            )
        values = values[:mrl_truncate_to]

    if len(values) != target_dims:
        raise ProviderCallError(
            provider_id=provider_id,
            model_id=model_id,
            reason_code="invalid_response",
            message=f"Embedding vector dim mismatch (got {len(values)}, expected {target_dims}).",
            retryable=True,
            triggers_cooldown=False,
        )

    if normalization_mode == "l2_manual" and len(values) < native_dims:
        norm = math.sqrt(sum(v * v for v in values))
        if norm == 0.0 or not math.isfinite(norm):
            raise ProviderCallError(
                provider_id=provider_id,
                model_id=model_id,
                reason_code="invalid_response",
                message="Zero-norm embedding vector cannot be L2-normalized.",
                retryable=True,
                triggers_cooldown=False,
            )
        return [v / norm for v in values]

    return values


async def iter_sse_data_lines(response: httpx.Response) -> AsyncIterator[str]:
    """Yield raw SSE `data:` payload strings, skipping blank lines and comment frames."""
    async for raw_line in response.aiter_lines():
        line = raw_line.strip()
        if not line or line.startswith(":"):
            continue
        if line.startswith("data:"):
            yield line[5:].strip()


async def iter_sse_events(response: httpx.Response) -> AsyncIterator[tuple[str | None, str]]:
    """Yield `(event_name, data_str)` tuples for event-typed SSE streams (e.g. Anthropic)."""
    current_event: str | None = None
    data_lines: list[str] = []
    async for raw_line in response.aiter_lines():
        line = raw_line.rstrip("\r")
        if not line:
            if data_lines:
                yield current_event, "\n".join(data_lines)
                data_lines = []
            current_event = None
            continue
        if line.startswith(":"):
            continue
        if line.startswith("event:"):
            current_event = line[6:].strip()
        elif line.startswith("data:"):
            data_lines.append(line[5:].lstrip())
    if data_lines:
        yield current_event, "\n".join(data_lines)
