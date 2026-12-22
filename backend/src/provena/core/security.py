from __future__ import annotations

import asyncio
import hashlib
import hmac
import secrets
import time
from typing import TYPE_CHECKING, Literal

from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from provena.core.config import MIN_SIGNING_KEY_BYTES, Settings
from provena.core.errors import ForbiddenError, UnauthorizedError

if TYPE_CHECKING:
    from uuid import UUID

MIN_PASSWORD_CHARS = 8
MAX_PASSWORD_CHARS = 1024
SESSION_TOKEN_BYTES = 32

SignedResourceType = Literal["original", "asset"]
_VALID_RESOURCE_TYPES: frozenset[str] = frozenset({"original", "asset"})


def build_password_hasher(settings: Settings) -> PasswordHasher:
    """Construct an Argon2id hasher strictly from env-tunable memory/time/parallelism settings."""
    return PasswordHasher(
        time_cost=settings.ARGON2_TIME_COST,
        memory_cost=settings.ARGON2_MEMORY_COST_KIB,
        parallelism=settings.ARGON2_PARALLELISM,
        type=Type.ID,
    )


def _verify_password_sync(hasher: PasswordHasher, password_hash: str, password: str) -> bool:
    try:
        return bool(hasher.verify(password_hash, password))
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


async def hash_password(
    password: str,
    *,
    hasher: PasswordHasher,
    argon2_semaphore: asyncio.Semaphore,
) -> str:
    """Hash a password with Argon2id strictly inside Semaphore(1) + asyncio.to_thread."""
    if not password:
        msg = "Password must not be empty."
        raise ValueError(msg)
    if len(password) > MAX_PASSWORD_CHARS:
        msg = f"Password exceeds maximum length of {MAX_PASSWORD_CHARS} characters."
        raise ValueError(msg)
    async with argon2_semaphore:
        return await asyncio.to_thread(hasher.hash, password)


async def verify_password(
    password: str,
    password_hash: str,
    *,
    hasher: PasswordHasher,
    argon2_semaphore: asyncio.Semaphore,
) -> bool:
    """Verify an Argon2id password hash strictly inside Semaphore(1) + asyncio.to_thread."""
    if not password or not password_hash or len(password) > MAX_PASSWORD_CHARS:
        return False
    async with argon2_semaphore:
        return await asyncio.to_thread(_verify_password_sync, hasher, password_hash, password)


def generate_session_token() -> str:
    """Generate a CSPRNG opaque session token (256 bits of entropy)."""
    return secrets.token_urlsafe(SESSION_TOKEN_BYTES)


def hash_session_token(token: str) -> str:
    """Hash an opaque session token with SHA-256 for storage at rest."""
    cleaned = token.strip()
    if not cleaned:
        msg = "Session token must not be empty."
        raise ValueError(msg)
    return hashlib.sha256(cleaned.encode("utf-8")).hexdigest()


def hash_client_ip(ip: str | None, *, key: str) -> str | None:
    """Return keyed HMAC-SHA256 hash of a client IP so raw IPs are not stored at rest."""
    if ip is None or not ip.strip():
        return None
    key_bytes = key.strip().encode("utf-8")
    if len(key_bytes) < MIN_SIGNING_KEY_BYTES:
        msg = f"IP hash key must be at least {MIN_SIGNING_KEY_BYTES} bytes."
        raise ValueError(msg)
    return hmac.new(key_bytes, ip.strip().encode("utf-8"), hashlib.sha256).hexdigest()


def _normalize_signing_key(signing_key: str | bytes) -> bytes:
    key_bytes = signing_key.strip().encode("utf-8") if isinstance(signing_key, str) else signing_key
    if len(key_bytes) < MIN_SIGNING_KEY_BYTES:
        msg = f"ASSET_URL_SIGNING_KEY must be at least {MIN_SIGNING_KEY_BYTES} bytes."
        raise ValueError(msg)
    return key_bytes


def _validate_resource_binding(resource_type: str, resource_id: UUID | str) -> tuple[str, str]:
    if resource_type not in _VALID_RESOURCE_TYPES:
        msg = f"Invalid signed resource type: {resource_type!r}."
        raise ValueError(msg)
    rid = str(resource_id).strip().lower()
    if not rid:
        msg = "resource_id must not be empty."
        raise ValueError(msg)
    if ":" in rid:
        msg = "resource_id must not contain colon delimiters."
        raise ValueError(msg)
    return resource_type, rid


def _compute_resource_hmac(
    resource_type: str,
    rid: str,
    exp: int,
    key_bytes: bytes,
) -> str:
    canonical = f"{resource_type}:{rid}:{exp}".encode()
    return hmac.new(key_bytes, canonical, hashlib.sha256).hexdigest()


def sign_resource_url_params(
    resource_type: SignedResourceType,
    resource_id: UUID | str,
    *,
    signing_key: str | bytes,
    expires_in: int,
    now: int | None = None,
) -> tuple[int, str]:
    """Sign canonical '{resource_type}:{resource_id}:{exp}' via HMAC-SHA256."""
    key_bytes = _normalize_signing_key(signing_key)
    rtype, rid = _validate_resource_binding(resource_type, resource_id)
    if isinstance(expires_in, bool) or not isinstance(expires_in, int) or expires_in <= 0:
        msg = "expires_in must be a positive integer."
        raise ValueError(msg)
    base_ts = int(time.time()) if now is None else int(now)
    exp = base_ts + expires_in
    sig = _compute_resource_hmac(rtype, rid, exp, key_bytes)
    return exp, sig


def build_signed_resource_url(  # noqa: PLR0913 — explicit resource-bound signing contract
    resource_type: SignedResourceType,
    resource_id: UUID | str,
    *,
    backend_origin: str,
    signing_key: str | bytes,
    expires_in: int,
    now: int | None = None,
) -> str:
    """Build a full absolute local-mode HMAC-signed streaming URL."""
    exp, sig = sign_resource_url_params(
        resource_type,
        resource_id,
        signing_key=signing_key,
        expires_in=expires_in,
        now=now,
    )
    origin = backend_origin.rstrip("/")
    rid = str(resource_id).strip().lower()
    if resource_type == "original":
        return f"{origin}/api/v1/documents/{rid}/original?exp={exp}&sig={sig}"
    return f"{origin}/api/v1/assets/{rid}?exp={exp}&sig={sig}"


def verify_resource_url_signature(  # noqa: PLR0913 — explicit verification parameters
    resource_type: SignedResourceType,
    resource_id: UUID | str,
    *,
    exp: int | str | None,
    sig: str | None,
    signing_key: str | bytes,
    now: int | None = None,
) -> None:
    """Verify a resource-bound HMAC URL signature in constant time.

    Raises UnauthorizedError (401) for missing or expired parameters and ForbiddenError (403)
    for tampered, malformed, or cross-resource-replayed signatures (checked before expiry so
    forged signatures cannot probe expiry state).
    """
    key_bytes = _normalize_signing_key(signing_key)
    rtype, rid = _validate_resource_binding(resource_type, resource_id)

    if exp is None or sig is None or not str(sig).strip():
        msg = "Signed URL is missing required authentication parameters."
        raise UnauthorizedError(msg)

    if isinstance(exp, bool):
        msg = "Invalid signed URL signature."
        raise ForbiddenError(msg)
    try:
        exp_int = int(exp)
    except (TypeError, ValueError) as exc:
        msg = "Invalid signed URL signature."
        raise ForbiddenError(msg) from exc
    if exp_int <= 0:
        msg = "Invalid signed URL signature."
        raise ForbiddenError(msg)

    expected = _compute_resource_hmac(rtype, rid, exp_int, key_bytes)
    provided = sig.strip().lower()
    if not hmac.compare_digest(expected, provided):
        msg = "Invalid signed URL signature."
        raise ForbiddenError(msg)

    current_ts = int(time.time()) if now is None else int(now)
    if current_ts >= exp_int:
        msg = "Signed URL has expired."
        raise UnauthorizedError(msg)
