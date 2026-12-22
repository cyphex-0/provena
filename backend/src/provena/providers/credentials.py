from __future__ import annotations

import ipaddress
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal
from uuid import UUID, uuid4

import httpx
import structlog
from sqlalchemy import delete, func, or_, select

from provena.core.config import ProviderConfig, Settings, load_settings
from provena.core.errors import (
    ErrorCode,
    NotFoundError,
    ProvenaValidationError,
    SSRFBlockedError,
)
from provena.core.http_client import (
    HostResolver,
    create_ssrf_safe_client,
    validate_ip_address,
    validate_outbound_url,
)
from provena.core.logging import redact_text, registered_secret
from provena.core.security import (
    ByokKeyring,
    CredentialOwner,
    CredentialOwnerType,
    format_masked_preview,
    zero_bytearray,
)
from provena.db.models.provider import (
    FALLBACK_ROLE_GROUPS,
    ROUTING_ROLES,
    FallbackPriority,
    ProviderCooldown,
    ProviderCredential,
    ProviderUsageEvent,
    RoutingConfig,
)
from provena.db.models.workspace import EmbeddingProfile, Workspace

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Sequence

    from sqlalchemy.ext.asyncio import AsyncSession

    from provena.auth.service import Principal
    from provena.providers.catalog import CatalogService

logger = structlog.get_logger("provena.providers.credentials")

UsageWindow = Literal["24h", "7d", "30d", "all"]
_WINDOW_DELTAS: dict[str, timedelta] = {
    "24h": timedelta(hours=24),
    "7d": timedelta(days=7),
    "30d": timedelta(days=30),
}
_ANTHROPIC_VERSION = "2023-06-01"
_HTTP_OK_MIN = 200
_HTTP_OK_MAX = 300
_HTTP_UNAUTHORIZED = 401
_HTTP_FORBIDDEN = 403
_HTTP_RATE_LIMITED = 429
_HTTP_SERVER_ERR_MIN = 500
_PROBE_CONNECT_TIMEOUT = 5.0
_PROBE_READ_TIMEOUT = 10.0


@dataclass(frozen=True)
class CredentialCard:
    provider_id: str
    display_name: str
    has_key: bool
    masked_preview: str | None
    key_last4: str | None
    custom_base_url: str | None
    is_active: bool
    data_collection_deny: bool
    supports_data_collection_deny: bool
    requires_custom_base_url: bool
    has_system_key: bool
    privacy_tier: str
    privacy_notice: str
    last_test_status: str | None
    last_test_latency_ms: int | None
    last_test_error: str | None
    last_tested_at: datetime | None


@dataclass(frozen=True)
class ProbeResult:
    ok: bool
    latency_ms: int
    error_code: str | None = None
    error_message: str | None = None


@dataclass(frozen=True)
class RoutingAssignmentInput:
    role: str
    provider_id: str | None
    model_id: str | None


@dataclass(frozen=True)
class FallbackItemInput:
    provider_id: str
    model_id: str
    priority_order: int
    is_enabled: bool


@dataclass(frozen=True)
class RoutingEntry:
    provider_id: str
    model_id: str
    is_override: bool


@dataclass(frozen=True)
class RoutingUpdateResult:
    routing_matrix: dict[str, RoutingEntry | None]
    reindex_required: bool
    affected_workspace_ids: list[UUID]


@dataclass(frozen=True)
class FallbackGroupEntry:
    provider_id: str
    model_id: str
    priority_order: int
    is_enabled: bool


@dataclass(frozen=True)
class FallbackGroup:
    role_group: str
    is_override: bool
    items: list[FallbackGroupEntry]


@dataclass(frozen=True)
class CooldownEntry:
    provider_id: str
    model_id: str
    scope_key: str
    failure_count: int
    cooldown_until: datetime | None
    last_error_code: str | None


@dataclass(frozen=True)
class ProviderSettingsView:
    credentials: list[CredentialCard]
    routing_matrix: dict[str, RoutingEntry | None]
    fallback_priorities: list[FallbackGroup]
    cooldowns: list[CooldownEntry]


@dataclass(frozen=True)
class UsageTotals:
    requests: int
    input_tokens: int
    output_tokens: int
    failover_count: int
    estimated_cost_usd: float


@dataclass(frozen=True)
class ProviderUsageRow:
    provider_id: str
    requests: int
    input_tokens: int
    output_tokens: int
    failover_count: int
    rate_limited_count: int
    error_count: int
    estimated_cost_usd: float


@dataclass(frozen=True)
class UsageView:
    window: UsageWindow
    totals: UsageTotals
    by_provider: list[ProviderUsageRow]


def owner_from_principal(principal: Principal) -> CredentialOwner:
    """Resolve strict owner binding (user account if signed in, else anonymous session)."""
    if principal.user_id is not None:
        return CredentialOwner("user", principal.user_id)
    return CredentialOwner("session", principal.session_id)


def _owner_filter(model_cls: Any, owner: CredentialOwner) -> Any:
    if owner.owner_type == "user":
        return model_cls.owner_user_id == owner.owner_id
    return model_cls.owner_session_id == owner.owner_id


def _owner_columns(owner: CredentialOwner) -> dict[str, UUID | None]:
    if owner.owner_type == "user":
        return {"owner_user_id": owner.owner_id, "owner_session_id": None}
    return {"owner_user_id": None, "owner_session_id": owner.owner_id}


def _scope_key(owner: CredentialOwner) -> str:
    return f"{owner.owner_type}:{owner.owner_id}"


def _build_credential_card(
    provider: ProviderConfig,
    row: ProviderCredential | None,
    *,
    catalog: CatalogService,
) -> CredentialCard:
    if row is None:
        return CredentialCard(
            provider_id=provider.id,
            display_name=provider.display_name,
            has_key=False,
            masked_preview=None,
            key_last4=None,
            custom_base_url=None,
            is_active=False,
            data_collection_deny=False,
            supports_data_collection_deny=provider.supports_data_collection_deny,
            requires_custom_base_url=provider.requires_custom_base_url,
            has_system_key=catalog.has_system_key(provider.id),
            privacy_tier=provider.privacy_tier,
            privacy_notice=provider.privacy_notice,
            last_test_status=None,
            last_test_latency_ms=None,
            last_test_error=None,
            last_tested_at=None,
        )
    return CredentialCard(
        provider_id=provider.id,
        display_name=provider.display_name,
        has_key=True,
        masked_preview=format_masked_preview(row.key_prefix_hint, row.key_last4),
        key_last4=row.key_last4,
        custom_base_url=row.custom_base_url,
        is_active=row.is_active,
        data_collection_deny=row.data_collection_deny,
        supports_data_collection_deny=provider.supports_data_collection_deny,
        requires_custom_base_url=provider.requires_custom_base_url,
        has_system_key=catalog.has_system_key(provider.id),
        privacy_tier=provider.privacy_tier,
        privacy_notice=provider.privacy_notice,
        last_test_status=row.last_test_status,
        last_test_latency_ms=row.last_test_latency_ms,
        last_test_error=row.last_test_error,
        last_tested_at=row.last_tested_at,
    )


def validate_custom_base_url(raw_url: str, *, settings: Settings) -> str:
    """Validate a custom BYOK base URL against SSRF policy including IP literals and localhost."""
    cleaned = raw_url.strip()
    if not cleaned:
        msg = "custom_base_url must not be empty."
        raise ProvenaValidationError(msg)
    parsed = validate_outbound_url(
        cleaned,
        allow_private=settings.ALLOW_PRIVATE_CUSTOM_ENDPOINTS,
        allow_http=settings.ALLOW_HTTP_CUSTOM_ENDPOINTS,
    )
    host = parsed.host.strip("[]").rstrip(".").lower()
    if (host == "localhost" or host.endswith(".localhost")) and (
        not settings.ALLOW_PRIVATE_CUSTOM_ENDPOINTS
    ):
        msg = "Loopback hostname is blocked by SSRF policy."
        raise SSRFBlockedError(msg)
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        validate_ip_address(host, allow_private=settings.ALLOW_PRIVATE_CUSTOM_ENDPOINTS)
    return str(parsed).rstrip("/")


def build_auth_headers(provider: ProviderConfig, api_key: str) -> dict[str, str]:
    """Build outbound auth headers strictly from catalog auth_header_mode (never URL params)."""
    if provider.auth_header_mode == "x_goog_api_key":
        return {"x-goog-api-key": api_key}
    if provider.auth_header_mode == "x_api_key_anthropic":
        return {"x-api-key": api_key, "anthropic-version": _ANTHROPIC_VERSION}
    return {"Authorization": f"Bearer {api_key}"}


def _validate_credential_input(  # noqa: PLR0913 — explicit validation inputs
    provider: ProviderConfig,
    *,
    existing: ProviderCredential | None,
    api_key: str | None,
    custom_base_url: str | None,
    data_collection_deny: bool,
    settings: Settings,
) -> tuple[str | None, str | None]:
    if not provider.supports_byok:
        msg = f"Provider '{provider.id}' does not support BYOK credentials."
        raise ProvenaValidationError(msg)
    if data_collection_deny and not provider.supports_data_collection_deny:
        msg = f"Provider '{provider.id}' does not support data_collection_deny."
        raise ProvenaValidationError(msg)

    normalized_url: str | None
    if provider.requires_custom_base_url:
        if custom_base_url is not None:
            normalized_url = validate_custom_base_url(custom_base_url, settings=settings)
        elif existing is not None and existing.custom_base_url:
            normalized_url = existing.custom_base_url
        else:
            msg = "custom_base_url is required for this provider."
            raise ProvenaValidationError(msg)
    else:
        if custom_base_url is not None:
            msg = f"custom_base_url is not allowed for provider '{provider.id}'."
            raise ProvenaValidationError(msg)
        normalized_url = None

    cleaned_key = api_key.strip() if api_key is not None else None
    if existing is None and not cleaned_key:
        msg = "api_key is required when saving a new provider credential."
        raise ProvenaValidationError(msg)
    if api_key is not None and not cleaned_key:
        msg = "api_key must not be empty."
        raise ProvenaValidationError(msg)
    return cleaned_key, normalized_url


def _reset_test_status(row: ProviderCredential) -> None:
    row.last_test_status = None
    row.last_test_latency_ms = None
    row.last_test_error = None
    row.last_tested_at = None


async def upsert_credential(  # noqa: PLR0913 — explicit service parameters
    session: AsyncSession,
    *,
    owner: CredentialOwner,
    provider_id: str,
    api_key: str | None,
    custom_base_url: str | None,
    is_active: bool,
    data_collection_deny: bool,
    catalog: CatalogService,
    keyring: ByokKeyring,
    settings: Settings,
) -> CredentialCard:
    """Create or update a caller-scoped encrypted BYOK credential returning masked metadata."""
    provider = catalog.require_provider(provider_id)
    existing = (
        await session.execute(
            select(ProviderCredential).where(
                _owner_filter(ProviderCredential, owner),
                ProviderCredential.provider_id == provider.id,
            )
        )
    ).scalar_one_or_none()

    cleaned_key, normalized_url = _validate_credential_input(
        provider,
        existing=existing,
        api_key=api_key,
        custom_base_url=custom_base_url,
        data_collection_deny=data_collection_deny,
        settings=settings,
    )
    now = datetime.now(UTC)

    if cleaned_key is not None:
        with registered_secret(cleaned_key):
            try:
                envelope = keyring.encrypt_api_key(
                    cleaned_key,
                    owner_type=owner.owner_type,
                    owner_id=owner.owner_id,
                    provider_id=provider.id,
                )
            except ValueError as exc:
                raise ProvenaValidationError(str(exc)) from exc
        cleaned_key = ""
    else:
        envelope = None

    if existing is None:
        assert envelope is not None  # noqa: S101 — guaranteed by _validate_credential_input
        cols = _owner_columns(owner)
        row = ProviderCredential(
            id=uuid4(),
            owner_user_id=cols["owner_user_id"],
            owner_session_id=cols["owner_session_id"],
            provider_id=provider.id,
            custom_base_url=normalized_url,
            encrypted_dek=envelope.encrypted_dek,
            dek_nonce=envelope.dek_nonce,
            encrypted_secret=envelope.encrypted_secret,
            secret_nonce=envelope.secret_nonce,
            kek_version=envelope.kek_version,
            hmac_fingerprint=envelope.hmac_fingerprint,
            key_last4=envelope.key_last4,
            key_prefix_hint=envelope.key_prefix_hint,
            is_active=is_active,
            data_collection_deny=data_collection_deny,
            created_at=now,
            updated_at=now,
        )
        session.add(row)
    else:
        url_changed = existing.custom_base_url != normalized_url
        key_changed = (
            envelope is not None and envelope.hmac_fingerprint != existing.hmac_fingerprint
        )
        existing.custom_base_url = normalized_url
        existing.is_active = is_active
        existing.data_collection_deny = data_collection_deny
        existing.updated_at = now
        if envelope is not None:
            existing.encrypted_dek = envelope.encrypted_dek
            existing.dek_nonce = envelope.dek_nonce
            existing.encrypted_secret = envelope.encrypted_secret
            existing.secret_nonce = envelope.secret_nonce
            existing.kek_version = envelope.kek_version
            existing.hmac_fingerprint = envelope.hmac_fingerprint
            existing.key_last4 = envelope.key_last4
            existing.key_prefix_hint = envelope.key_prefix_hint
        if key_changed or url_changed:
            _reset_test_status(existing)
        row = existing

    await session.commit()
    await session.refresh(row)
    return _build_credential_card(provider, row, catalog=catalog)


async def delete_credential(
    session: AsyncSession,
    *,
    owner: CredentialOwner,
    provider_id: str,
    catalog: CatalogService,
) -> None:
    """Delete strictly the caller's BYOK credential for provider_id."""
    provider = catalog.require_provider(provider_id)
    result = await session.execute(
        delete(ProviderCredential).where(
            _owner_filter(ProviderCredential, owner),
            ProviderCredential.provider_id == provider.id,
        )
    )
    raw_rc = getattr(result, "rowcount", 0)
    if not raw_rc:
        await session.rollback()
        msg = "Credential not found."
        raise NotFoundError(msg)
    await session.commit()


async def rebind_credential_owner(
    session: AsyncSession,
    from_session_id: UUID,
    to_user_id: UUID,
    *,
    keyring: ByokKeyring | None = None,
) -> int:
    """Transactionally re-wrap anonymous session BYOK credentials to a registered user AAD.

    Runs strictly inside the caller's active database transaction (flushes, never commits).
    Colliding provider_id rows already owned by to_user_id are dropped without decrypting
    to avoid unique-index IntegrityError during login(merge_anonymous_workspaces=True).
    """
    anon_rows = list(
        (
            await session.execute(
                select(ProviderCredential).where(
                    ProviderCredential.owner_session_id == from_session_id
                )
            )
        )
        .scalars()
        .all()
    )
    if not anon_rows:
        return 0

    active_keyring = keyring if keyring is not None else ByokKeyring.from_settings(load_settings())
    existing_user_providers = set(
        (
            await session.execute(
                select(ProviderCredential.provider_id).where(
                    ProviderCredential.owner_user_id == to_user_id
                )
            )
        )
        .scalars()
        .all()
    )

    now = datetime.now(UTC)
    rebound_count = 0
    for row in anon_rows:
        if row.provider_id in existing_user_providers:
            await session.delete(row)
            continue

        plain_buf = active_keyring.decrypt_api_key_bytes(
            encrypted_dek=row.encrypted_dek,
            dek_nonce=row.dek_nonce,
            encrypted_secret=row.encrypted_secret,
            secret_nonce=row.secret_nonce,
            owner_type="session",
            owner_id=from_session_id,
            provider_id=row.provider_id,
            kek_version=row.kek_version,
        )
        transient_secret = ""
        try:
            transient_secret = plain_buf.decode("utf-8")
            with registered_secret(transient_secret):
                new_env = active_keyring.encrypt_api_key(
                    transient_secret,
                    owner_type="user",
                    owner_id=to_user_id,
                    provider_id=row.provider_id,
                )
            row.owner_user_id = to_user_id
            row.owner_session_id = None
            row.encrypted_dek = new_env.encrypted_dek
            row.dek_nonce = new_env.dek_nonce
            row.encrypted_secret = new_env.encrypted_secret
            row.secret_nonce = new_env.secret_nonce
            row.kek_version = new_env.kek_version
            row.hmac_fingerprint = new_env.hmac_fingerprint
            row.key_last4 = new_env.key_last4
            row.key_prefix_hint = new_env.key_prefix_hint
            row.updated_at = now
            existing_user_providers.add(row.provider_id)
            rebound_count += 1
        finally:
            zero_bytearray(plain_buf)
            transient_secret = ""

    await session.flush()
    logger.info("byok_credentials_rebound", rebound_count=rebound_count)
    return rebound_count


def make_rebind_credential_owner_hook(
    keyring: ByokKeyring,
) -> Callable[[AsyncSession, UUID, UUID], Awaitable[int]]:
    """Bind a ByokKeyring to AuthService's RebindCredentialOwnerHook signature."""

    async def _hook(session: AsyncSession, from_session_id: UUID, to_user_id: UUID) -> int:
        return await rebind_credential_owner(session, from_session_id, to_user_id, keyring=keyring)

    return _hook


def _resolve_row_owner(row: ProviderCredential) -> tuple[CredentialOwnerType, UUID]:
    has_user = row.owner_user_id is not None
    has_session = row.owner_session_id is not None
    if has_user == has_session:
        msg = "Credential row violates single-owner invariant."
        raise ValueError(msg)
    if row.owner_user_id is not None:
        return "user", row.owner_user_id
    assert row.owner_session_id is not None  # noqa: S101 — guaranteed above
    return "session", row.owner_session_id


async def rekey_credentials_to_active_kek(
    session: AsyncSession,
    *,
    keyring: ByokKeyring,
) -> int:
    """Zero-downtime rotation helper upgrading user and session envelopes to active KEK."""
    target_version = keyring.active_kek_version
    rows = list(
        (
            await session.execute(
                select(ProviderCredential).where(ProviderCredential.kek_version != target_version)
            )
        )
        .scalars()
        .all()
    )
    now = datetime.now(UTC)
    rotated_count = 0
    for row in rows:
        owner_type, owner_id = _resolve_row_owner(row)
        rewrapped = keyring.rewrap_dek_to_active_kek(
            encrypted_dek=row.encrypted_dek,
            dek_nonce=row.dek_nonce,
            encrypted_secret=row.encrypted_secret,
            secret_nonce=row.secret_nonce,
            owner_type=owner_type,
            owner_id=owner_id,
            provider_id=row.provider_id,
            kek_version=row.kek_version,
        )
        if rewrapped.rotated:
            row.encrypted_dek = rewrapped.encrypted_dek
            row.dek_nonce = rewrapped.dek_nonce
            row.encrypted_secret = rewrapped.encrypted_secret
            row.secret_nonce = rewrapped.secret_nonce
            row.kek_version = rewrapped.kek_version
            row.updated_at = now
            rotated_count += 1
    await session.flush()
    logger.info(
        "byok_credentials_rekeyed",
        rotated_count=rotated_count,
        target_kek_version=target_version,
    )
    return rotated_count


def _build_probe_url(
    provider: ProviderConfig,
    *,
    target_base_url: str | None,
    settings: Settings,
) -> tuple[str | None, ProbeResult | None]:
    if not provider.models_path:
        return None, ProbeResult(
            ok=False,
            latency_ms=0,
            error_code=ErrorCode.VALIDATION_ERROR.value,
            error_message="Live connection probe endpoint is not configured for this provider.",
        )
    base_url = target_base_url if target_base_url is not None else provider.base_url
    if not base_url:
        return None, ProbeResult(
            ok=False,
            latency_ms=0,
            error_code=ErrorCode.VALIDATION_ERROR.value,
            error_message="Endpoint URL is required to test this provider.",
        )
    path = provider.models_path
    if "{account_id}" in path:
        account_id = (
            getattr(settings, provider.account_id_env_var, None)
            if provider.account_id_env_var
            else None
        )
        if not isinstance(account_id, str) or not account_id.strip():
            return None, ProbeResult(
                ok=False,
                latency_ms=0,
                error_code=ErrorCode.VALIDATION_ERROR.value,
                error_message="Account ID is not configured on the server for live probing.",
            )
        path = path.replace("{account_id}", account_id.strip())
    return base_url.rstrip("/") + "/" + path.lstrip("/"), None


def _map_http_probe_response(status_code: int, *, latency_ms: int) -> ProbeResult:
    if _HTTP_OK_MIN <= status_code < _HTTP_OK_MAX:
        return ProbeResult(ok=True, latency_ms=latency_ms)
    if status_code in {_HTTP_UNAUTHORIZED, _HTTP_FORBIDDEN}:
        return ProbeResult(
            ok=False,
            latency_ms=latency_ms,
            error_code=ErrorCode.PROVIDER_AUTH_FAILED.value,
            error_message="Upstream AI provider rejected the API key.",
        )
    if status_code == _HTTP_RATE_LIMITED:
        return ProbeResult(
            ok=False,
            latency_ms=latency_ms,
            error_code=ErrorCode.ALL_PROVIDERS_RATE_LIMITED.value,
            error_message="Provider rate limit reached during connection probe.",
        )
    if status_code >= _HTTP_SERVER_ERR_MIN:
        return ProbeResult(
            ok=False,
            latency_ms=latency_ms,
            error_code=ErrorCode.INTERNAL_ERROR.value,
            error_message=f"Provider returned HTTP {status_code}.",
        )
    return ProbeResult(
        ok=False,
        latency_ms=latency_ms,
        error_code=ErrorCode.VALIDATION_ERROR.value,
        error_message=f"Provider probe returned HTTP {status_code}.",
    )


async def _execute_probe_http(  # noqa: PLR0913 — explicit transport/resolver hooks
    probe_url: str,
    *,
    provider: ProviderConfig,
    api_key: str,
    settings: Settings,
    http_transport: httpx.AsyncBaseTransport | None,
    resolver: HostResolver | None,
) -> ProbeResult:
    headers = build_auth_headers(provider, api_key)
    start = time.perf_counter()
    with registered_secret(api_key):
        try:
            async with create_ssrf_safe_client(
                allow_private=settings.ALLOW_PRIVATE_CUSTOM_ENDPOINTS,
                allow_http=settings.ALLOW_HTTP_CUSTOM_ENDPOINTS,
                connect_timeout=_PROBE_CONNECT_TIMEOUT,
                read_timeout=_PROBE_READ_TIMEOUT,
                resolver=resolver,
                transport=http_transport,
            ) as client:
                response = await client.get(probe_url, headers=headers)
        except SSRFBlockedError:
            latency_ms = max(0, int((time.perf_counter() - start) * 1000))
            return ProbeResult(
                ok=False,
                latency_ms=latency_ms,
                error_code=ErrorCode.SSRF_BLOCKED.value,
                error_message="Outbound endpoint blocked by SSRF security policy.",
            )
        except httpx.TimeoutException:
            latency_ms = max(0, int((time.perf_counter() - start) * 1000))
            return ProbeResult(
                ok=False,
                latency_ms=latency_ms,
                error_code=ErrorCode.PROVIDER_TIMEOUT.value,
                error_message="Provider connection probe timed out.",
            )
        except httpx.HTTPError:
            latency_ms = max(0, int((time.perf_counter() - start) * 1000))
            return ProbeResult(
                ok=False,
                latency_ms=latency_ms,
                error_code=ErrorCode.INTERNAL_ERROR.value,
                error_message="Could not connect to provider endpoint.",
            )
    latency_ms = max(0, int((time.perf_counter() - start) * 1000))
    return _map_http_probe_response(response.status_code, latency_ms=latency_ms)


@dataclass(frozen=True)
class _SavedProbeState:
    credential_id: UUID | None
    saved_url: str | None
    envelope: tuple[bytes, bytes, bytes, bytes, str] | None


async def _load_saved_probe_state(
    session: AsyncSession,
    *,
    owner: CredentialOwner,
    provider_id: str,
) -> _SavedProbeState:
    existing = (
        await session.execute(
            select(ProviderCredential).where(
                _owner_filter(ProviderCredential, owner),
                ProviderCredential.provider_id == provider_id,
            )
        )
    ).scalar_one_or_none()
    state = (
        _SavedProbeState(
            credential_id=existing.id,
            saved_url=existing.custom_base_url.rstrip("/") if existing.custom_base_url else None,
            envelope=(
                existing.encrypted_dek,
                existing.dek_nonce,
                existing.encrypted_secret,
                existing.secret_nonce,
                existing.kek_version,
            ),
        )
        if existing is not None
        else _SavedProbeState(credential_id=None, saved_url=None, envelope=None)
    )
    if session.in_transaction():
        # Release DB read transaction before any outbound HTTP IO.
        await session.rollback()
    return state


def _ssrf_blocked_probe_result() -> ProbeResult:
    return ProbeResult(
        ok=False,
        latency_ms=0,
        error_code=ErrorCode.SSRF_BLOCKED.value,
        error_message="Outbound endpoint blocked by SSRF security policy.",
    )


def _resolve_probe_target_url(
    provider: ProviderConfig,
    *,
    draft_key: str | None,
    draft_url_raw: str | None,
    saved_url: str | None,
    settings: Settings,
) -> tuple[str | None, bool, ProbeResult | None]:
    normalized_draft_url: str | None = None
    if draft_url_raw is not None:
        try:
            normalized_draft_url = validate_custom_base_url(draft_url_raw, settings=settings)
        except SSRFBlockedError:
            return None, False, _ssrf_blocked_probe_result()

    # Prevent saved-key exfiltration: refuse sending a saved key to a different unsaved host.
    if draft_key is None and normalized_draft_url is not None and normalized_draft_url != saved_url:
        return (
            None,
            False,
            ProbeResult(
                ok=False,
                latency_ms=0,
                error_code=ErrorCode.VALIDATION_ERROR.value,
                error_message="Provide an API key when testing a new custom endpoint URL.",
            ),
        )

    is_saved_probe = draft_key is None and (
        normalized_draft_url is None or normalized_draft_url == saved_url
    )
    target_base_url = normalized_draft_url if normalized_draft_url is not None else saved_url
    if provider.requires_custom_base_url and target_base_url is not None:
        try:
            target_base_url = validate_custom_base_url(target_base_url, settings=settings)
        except SSRFBlockedError:
            return None, False, _ssrf_blocked_probe_result()

    probe_url, url_error = _build_probe_url(
        provider, target_base_url=target_base_url, settings=settings
    )
    return probe_url, is_saved_probe, url_error


async def _persist_probe_result(
    session: AsyncSession,
    *,
    saved_id: UUID,
    result: ProbeResult,
) -> None:
    now = datetime.now(UTC)
    safe_error = redact_text(result.error_message) if result.error_message else None
    async with session.begin():
        row = await session.get(ProviderCredential, saved_id)
        if row is not None:
            row.last_test_status = "ok" if result.ok else result.error_code
            row.last_test_latency_ms = result.latency_ms
            row.last_test_error = safe_error
            row.last_tested_at = now


async def probe_provider_connection(  # noqa: PLR0913 — explicit probe/DI parameters
    session: AsyncSession,
    *,
    owner: CredentialOwner,
    provider_id: str,
    api_key: str | None,
    custom_base_url: str | None,
    catalog: CatalogService,
    keyring: ByokKeyring,
    settings: Settings,
    http_transport: httpx.AsyncBaseTransport | None = None,
    resolver: HostResolver | None = None,
) -> ProbeResult:
    """Run an SSRF-safe live provider probe returning normalized errors (never HTTP 401)."""
    provider = catalog.require_provider(provider_id)
    if custom_base_url is not None and not provider.requires_custom_base_url:
        msg = f"custom_base_url is not allowed for provider '{provider.id}'."
        raise ProvenaValidationError(msg)

    draft_key = api_key.strip() if api_key is not None and api_key.strip() else None
    draft_url_raw = custom_base_url.strip() if custom_base_url is not None else None

    needs_saved = draft_key is None or (provider.requires_custom_base_url and draft_url_raw is None)
    saved = (
        await _load_saved_probe_state(session, owner=owner, provider_id=provider.id)
        if needs_saved
        else _SavedProbeState(credential_id=None, saved_url=None, envelope=None)
    )

    probe_url, is_saved_probe, url_error = _resolve_probe_target_url(
        provider,
        draft_key=draft_key,
        draft_url_raw=draft_url_raw,
        saved_url=saved.saved_url,
        settings=settings,
    )
    if url_error is not None or probe_url is None:
        return url_error or ProbeResult(
            ok=False,
            latency_ms=0,
            error_code=ErrorCode.VALIDATION_ERROR.value,
            error_message="Probe endpoint unavailable.",
        )

    plain_buf: bytearray | None = None
    active_key = ""
    try:
        if draft_key is not None:
            active_key = draft_key
        elif saved.envelope is not None:
            enc_dek, dek_nonce, enc_secret, secret_nonce, kek_ver = saved.envelope
            plain_buf = keyring.decrypt_api_key_bytes(
                encrypted_dek=enc_dek,
                dek_nonce=dek_nonce,
                encrypted_secret=enc_secret,
                secret_nonce=secret_nonce,
                owner_type=owner.owner_type,
                owner_id=owner.owner_id,
                provider_id=provider.id,
                kek_version=kek_ver,
            )
            active_key = plain_buf.decode("utf-8")
        else:
            msg = "No saved credential found for this provider."
            raise NotFoundError(msg)

        result = await _execute_probe_http(
            probe_url,
            provider=provider,
            api_key=active_key,
            settings=settings,
            http_transport=http_transport,
            resolver=resolver,
        )
    finally:
        if plain_buf is not None:
            zero_bytearray(plain_buf)
        active_key = ""

    if is_saved_probe and saved.credential_id is not None:
        await _persist_probe_result(session, saved_id=saved.credential_id, result=result)

    return result


async def _build_routing_matrix(
    session: AsyncSession,
    *,
    owner: CredentialOwner,
    catalog: CatalogService,
) -> dict[str, RoutingEntry | None]:
    rows = (
        (await session.execute(select(RoutingConfig).where(_owner_filter(RoutingConfig, owner))))
        .scalars()
        .all()
    )
    overrides = {row.role: row for row in rows}
    matrix: dict[str, RoutingEntry | None] = {}
    for role in ROUTING_ROLES:
        override = overrides.get(role)
        if override is not None:
            matrix[role] = RoutingEntry(
                provider_id=override.provider_id,
                model_id=override.model_id,
                is_override=True,
            )
        else:
            default_ref = catalog.provider_catalog.default_routing.get(role)
            matrix[role] = (
                RoutingEntry(
                    provider_id=default_ref.provider_id,
                    model_id=default_ref.model_id,
                    is_override=False,
                )
                if default_ref is not None
                else None
            )
    return matrix


async def _build_fallback_groups(
    session: AsyncSession,
    *,
    owner: CredentialOwner,
    catalog: CatalogService,
) -> list[FallbackGroup]:
    rows = (
        (
            await session.execute(
                select(FallbackPriority)
                .where(_owner_filter(FallbackPriority, owner))
                .order_by(FallbackPriority.role_group.asc(), FallbackPriority.priority_order.asc())
            )
        )
        .scalars()
        .all()
    )
    by_group: dict[str, list[FallbackPriority]] = {}
    for row in rows:
        by_group.setdefault(row.role_group, []).append(row)

    groups: list[FallbackGroup] = []
    for role_group in FALLBACK_ROLE_GROUPS:
        saved = by_group.get(role_group)
        if saved:
            groups.append(
                FallbackGroup(
                    role_group=role_group,
                    is_override=True,
                    items=[
                        FallbackGroupEntry(
                            provider_id=r.provider_id,
                            model_id=r.model_id,
                            priority_order=r.priority_order,
                            is_enabled=r.is_enabled,
                        )
                        for r in saved
                    ],
                )
            )
        else:
            defaults = catalog.provider_catalog.default_fallbacks.get(role_group, ())
            groups.append(
                FallbackGroup(
                    role_group=role_group,
                    is_override=False,
                    items=[
                        FallbackGroupEntry(
                            provider_id=ref.provider_id,
                            model_id=ref.model_id,
                            priority_order=idx + 1,
                            is_enabled=True,
                        )
                        for idx, ref in enumerate(defaults)
                    ],
                )
            )
    return groups


async def get_provider_settings(
    session: AsyncSession,
    *,
    owner: CredentialOwner,
    catalog: CatalogService,
) -> ProviderSettingsView:
    """Return masked credentials, 6-role routing matrix, fallback lists, and scoped cooldowns."""
    cred_rows = (
        (
            await session.execute(
                select(ProviderCredential).where(_owner_filter(ProviderCredential, owner))
            )
        )
        .scalars()
        .all()
    )
    by_pid = {row.provider_id: row for row in cred_rows}
    credentials = [
        _build_credential_card(provider, by_pid.get(provider.id), catalog=catalog)
        for provider in catalog.provider_catalog.providers
        if provider.supports_byok
    ]
    routing_matrix = await _build_routing_matrix(session, owner=owner, catalog=catalog)
    fallback_priorities = await _build_fallback_groups(session, owner=owner, catalog=catalog)

    now = datetime.now(UTC)
    caller_scope = _scope_key(owner)
    cd_rows = (
        (
            await session.execute(
                select(ProviderCooldown).where(
                    ProviderCooldown.scope_key.in_(["system", caller_scope]),
                    or_(
                        ProviderCooldown.cooldown_until.is_(None),
                        ProviderCooldown.cooldown_until > now,
                    ),
                )
            )
        )
        .scalars()
        .all()
    )
    cooldowns = [
        CooldownEntry(
            provider_id=c.provider_id,
            model_id=c.model_id,
            scope_key=c.scope_key,
            failure_count=c.failure_count,
            cooldown_until=c.cooldown_until,
            last_error_code=c.last_error_code,
        )
        for c in cd_rows
    ]
    return ProviderSettingsView(
        credentials=credentials,
        routing_matrix=routing_matrix,
        fallback_priorities=fallback_priorities,
        cooldowns=cooldowns,
    )


def _validate_routing_assignments(
    assignments: Sequence[RoutingAssignmentInput],
    catalog: CatalogService,
) -> str | None:
    if not assignments:
        msg = "assignments must not be empty."
        raise ProvenaValidationError(msg)
    seen_roles: set[str] = set()
    effective_embedding_space: str | None = None

    for item in assignments:
        if item.role in seen_roles:
            msg = f"Duplicate routing role '{item.role}' in assignments."
            raise ProvenaValidationError(msg)
        seen_roles.add(item.role)
        if item.role not in ROUTING_ROLES:
            msg = f"Invalid routing role '{item.role}'."
            raise ProvenaValidationError(msg)

        has_pid = item.provider_id is not None
        has_mid = item.model_id is not None
        if has_pid != has_mid:
            msg = "Both provider_id and model_id must be provided together, or both null to reset."
            raise ProvenaValidationError(msg)

        if item.provider_id is None or item.model_id is None:
            if item.role == "embedding":
                default_ep = catalog.default_embedding_profile()
                effective_embedding_space = default_ep.space_key if default_ep is not None else None
            continue

        catalog.validate_role_assignment(item.role, item.provider_id, item.model_id)
        if item.role == "embedding":
            ep = catalog.get_embedding_profile_by_model(
                item.provider_id.strip(), item.model_id.strip()
            )
            effective_embedding_space = ep.space_key if ep is not None else None

    return effective_embedding_space


async def _flag_mismatched_workspaces(
    session: AsyncSession,
    *,
    owner: CredentialOwner,
    target_space_key: str,
    now: datetime,
) -> list[UUID]:
    stmt = (
        select(Workspace, EmbeddingProfile.space_key)
        .join(EmbeddingProfile, EmbeddingProfile.id == Workspace.embedding_profile_id)
        .where(
            Workspace.is_demo.is_(False),
            _owner_filter(Workspace, owner),
            Workspace.embedding_profile_id.is_not(None),
        )
    )
    rows = (await session.execute(stmt)).all()
    affected: list[UUID] = []
    for ws, ws_space_key in rows:
        if ws_space_key != target_space_key:
            ws.reindex_required = True
            ws.updated_at = now
            affected.append(ws.id)
    return affected


async def update_routing(
    session: AsyncSession,
    *,
    owner: CredentialOwner,
    assignments: Sequence[RoutingAssignmentInput],
    catalog: CatalogService,
) -> RoutingUpdateResult:
    """Persist role-to-provider/model overrides and flag workspaces on embedding-space change."""
    effective_embedding_space = _validate_routing_assignments(assignments, catalog)
    now = datetime.now(UTC)

    existing_rows = {
        row.role: row
        for row in (
            await session.execute(select(RoutingConfig).where(_owner_filter(RoutingConfig, owner)))
        )
        .scalars()
        .all()
    }
    cols = _owner_columns(owner)
    for item in assignments:
        existing = existing_rows.get(item.role)
        if item.provider_id is None or item.model_id is None:
            if existing is not None:
                await session.delete(existing)
        elif existing is not None:
            existing.provider_id = item.provider_id.strip()
            existing.model_id = item.model_id.strip()
            existing.updated_at = now
        else:
            session.add(
                RoutingConfig(
                    id=uuid4(),
                    owner_user_id=cols["owner_user_id"],
                    owner_session_id=cols["owner_session_id"],
                    role=item.role,
                    provider_id=item.provider_id.strip(),
                    model_id=item.model_id.strip(),
                    updated_at=now,
                )
            )

    affected_ws_ids: list[UUID] = []
    if effective_embedding_space is not None:
        affected_ws_ids = await _flag_mismatched_workspaces(
            session, owner=owner, target_space_key=effective_embedding_space, now=now
        )

    await session.commit()
    matrix = await _build_routing_matrix(session, owner=owner, catalog=catalog)
    return RoutingUpdateResult(
        routing_matrix=matrix,
        reindex_required=bool(affected_ws_ids),
        affected_workspace_ids=affected_ws_ids,
    )


async def update_fallback_order(
    session: AsyncSession,
    *,
    owner: CredentialOwner,
    role_group: str,
    items: Sequence[FallbackItemInput],
    catalog: CatalogService,
) -> FallbackGroup:
    """Atomically replace a caller's fallback priority ordering for one role_group."""
    if role_group not in FALLBACK_ROLE_GROUPS:
        msg = f"Invalid fallback role_group '{role_group}'."
        raise ProvenaValidationError(msg)

    seen_orders: set[int] = set()
    seen_models: set[tuple[str, str]] = set()
    for item in items:
        if item.priority_order < 0:
            msg = "priority_order must be non-negative."
            raise ProvenaValidationError(msg)
        if item.priority_order in seen_orders:
            msg = f"Duplicate priority_order {item.priority_order} in fallback list."
            raise ProvenaValidationError(msg)
        seen_orders.add(item.priority_order)
        pid = item.provider_id.strip()
        mid = item.model_id.strip()
        if (pid, mid) in seen_models:
            msg = f"Duplicate model '{pid}/{mid}' in fallback list."
            raise ProvenaValidationError(msg)
        seen_models.add((pid, mid))
        catalog.validate_fallback_item(role_group, pid, mid)

    await session.execute(
        delete(FallbackPriority).where(
            _owner_filter(FallbackPriority, owner),
            FallbackPriority.role_group == role_group,
        )
    )
    # Flush deletions first so reorders never collide with unique (owner, role_group, order).
    await session.flush()

    cols = _owner_columns(owner)
    sorted_items = sorted(items, key=lambda i: i.priority_order)
    for item in sorted_items:
        session.add(
            FallbackPriority(
                id=uuid4(),
                owner_user_id=cols["owner_user_id"],
                owner_session_id=cols["owner_session_id"],
                role_group=role_group,
                provider_id=item.provider_id.strip(),
                model_id=item.model_id.strip(),
                priority_order=item.priority_order,
                is_enabled=item.is_enabled,
            )
        )
    await session.commit()
    return FallbackGroup(
        role_group=role_group,
        is_override=True,
        items=[
            FallbackGroupEntry(
                provider_id=i.provider_id.strip(),
                model_id=i.model_id.strip(),
                priority_order=i.priority_order,
                is_enabled=i.is_enabled,
            )
            for i in sorted_items
        ],
    )


def _to_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


async def get_provider_usage(
    session: AsyncSession,
    *,
    owner: CredentialOwner,
    window: UsageWindow,
    from_ts: datetime | None,
    to_ts: datetime | None,
) -> UsageView:
    """Aggregate caller-isolated provider_usage_events over the requested time window."""
    utc_from = _to_utc(from_ts) if from_ts is not None else None
    utc_to = _to_utc(to_ts) if to_ts is not None else None
    if utc_from is not None and utc_to is not None and utc_from > utc_to:
        msg = "'from' timestamp must be less than or equal to 'to' timestamp."
        raise ProvenaValidationError(msg)

    clauses = [_owner_filter(ProviderUsageEvent, owner)]
    if utc_from is not None or utc_to is not None:
        if utc_from is not None:
            clauses.append(ProviderUsageEvent.created_at >= utc_from)
        if utc_to is not None:
            clauses.append(ProviderUsageEvent.created_at <= utc_to)
    elif window in _WINDOW_DELTAS:
        cutoff = datetime.now(UTC) - _WINDOW_DELTAS[window]
        clauses.append(ProviderUsageEvent.created_at >= cutoff)

    stmt = (
        select(
            ProviderUsageEvent.provider_id,
            func.count(ProviderUsageEvent.id),
            func.coalesce(func.sum(ProviderUsageEvent.input_tokens), 0),
            func.coalesce(func.sum(ProviderUsageEvent.output_tokens), 0),
            func.count(ProviderUsageEvent.id).filter(ProviderUsageEvent.is_failover.is_(True)),
            func.count(ProviderUsageEvent.id).filter(ProviderUsageEvent.status == "rate_limited"),
            func.count(ProviderUsageEvent.id).filter(ProviderUsageEvent.status == "error"),
            func.coalesce(func.sum(ProviderUsageEvent.estimated_cost_usd), 0),
        )
        .where(*clauses)
        .group_by(ProviderUsageEvent.provider_id)
        .order_by(ProviderUsageEvent.provider_id.asc())
    )
    rows = (await session.execute(stmt)).all()

    by_provider: list[ProviderUsageRow] = []
    tot_requests = 0
    tot_in = 0
    tot_out = 0
    tot_failovers = 0
    tot_cost = 0.0
    for pid, reqs, in_tok, out_tok, failovers, rl_count, err_count, cost in rows:
        req_i = int(reqs or 0)
        in_i = int(in_tok or 0)
        out_i = int(out_tok or 0)
        fo_i = int(failovers or 0)
        cost_f = round(float(cost or 0), 6)
        by_provider.append(
            ProviderUsageRow(
                provider_id=str(pid),
                requests=req_i,
                input_tokens=in_i,
                output_tokens=out_i,
                failover_count=fo_i,
                rate_limited_count=int(rl_count or 0),
                error_count=int(err_count or 0),
                estimated_cost_usd=cost_f,
            )
        )
        tot_requests += req_i
        tot_in += in_i
        tot_out += out_i
        tot_failovers += fo_i
        tot_cost += cost_f

    return UsageView(
        window=window,
        totals=UsageTotals(
            requests=tot_requests,
            input_tokens=tot_in,
            output_tokens=tot_out,
            failover_count=tot_failovers,
            estimated_cost_usd=round(tot_cost, 6),
        ),
        by_provider=by_provider,
    )
