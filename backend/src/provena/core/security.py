from __future__ import annotations

import asyncio
import base64
import binascii
import hashlib
import hmac
import secrets
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from provena.core.config import AES_256_KEY_BYTES, MIN_SIGNING_KEY_BYTES, Settings
from provena.core.errors import ForbiddenError, UnauthorizedError

if TYPE_CHECKING:
    from uuid import UUID

MIN_PASSWORD_CHARS = 8
MAX_PASSWORD_CHARS = 1024
SESSION_TOKEN_BYTES = 32

DEK_BYTES = 32
AES_GCM_NONCE_BYTES = 12
AES_GCM_TAG_BYTES = 16
MIN_API_KEY_CHARS = 8
MAX_API_KEY_CHARS = 4096
_PREFIX_DELIM_SCAN_CHARS = 6
_MIN_LEN_FOR_PREFIX_HINT = 12
_MIN_LEN_FOR_GENERIC_PREFIX = 16
_GENERIC_PREFIX_CHARS = 3
_MASK_GLYPHS = "••••"
_DECRYPTION_FAILED_MSG = "Credential decryption failed."

SignedResourceType = Literal["original", "asset"]
_VALID_RESOURCE_TYPES: frozenset[str] = frozenset({"original", "asset"})
CredentialOwnerType = Literal["user", "session"]
_VALID_OWNER_TYPES: frozenset[str] = frozenset({"user", "session"})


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


class CredentialDecryptionError(Exception):
    """Uniform non-oracle error raised for all BYOK envelope decryption failures."""

    def __init__(self) -> None:
        super().__init__(_DECRYPTION_FAILED_MSG)


@dataclass(frozen=True)
class CredentialOwner:
    """Semantic owner binding for BYOK credentials and provider settings."""

    owner_type: CredentialOwnerType
    owner_id: UUID


@dataclass(frozen=True)
class EncryptedCredentialEnvelope:
    """AES-256-GCM envelope ciphertext plus non-secret masked metadata."""

    encrypted_dek: bytes
    dek_nonce: bytes
    encrypted_secret: bytes
    secret_nonce: bytes
    kek_version: str
    hmac_fingerprint: str
    key_last4: str
    key_prefix_hint: str

    def __repr__(self) -> str:
        return (
            f"EncryptedCredentialEnvelope(kek_version={self.kek_version!r}, "
            f"key_last4={self.key_last4!r}, key_prefix_hint={self.key_prefix_hint!r})"
        )


@dataclass(frozen=True)
class RewrappedCredentialEnvelope:
    """Result of rotating an envelope credential to the active KEK version."""

    encrypted_dek: bytes
    dek_nonce: bytes
    encrypted_secret: bytes
    secret_nonce: bytes
    kek_version: str
    rotated: bool

    def __repr__(self) -> str:
        return (
            f"RewrappedCredentialEnvelope(kek_version={self.kek_version!r}, "
            f"rotated={self.rotated!r})"
        )


def zero_bytearray(buffer: bytearray) -> None:
    """Overwrite mutable secret buffer bytes in-place to minimize transient exposure."""
    for idx in range(len(buffer)):
        buffer[idx] = 0


def _validate_aad_component(value: str, label: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        msg = f"{label} must not be empty."
        raise ValueError(msg)
    if ":" in cleaned:
        msg = f"{label} must not contain colon delimiters."
        raise ValueError(msg)
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in cleaned):  # noqa: PLR2004
        msg = f"{label} must not contain whitespace or control characters."
        raise ValueError(msg)
    return cleaned


def build_credential_aad(
    owner_type: CredentialOwnerType,
    owner_id: UUID | str,
    provider_id: str,
    kek_version: str,
) -> bytes:
    """Build injective immutable AAD '{owner_type}:{owner_id}:{provider_id}:{kek_version}'."""
    if owner_type not in _VALID_OWNER_TYPES:
        msg = f"Invalid owner_type: {owner_type!r}."
        raise ValueError(msg)
    oid = _validate_aad_component(str(owner_id).lower(), "owner_id")
    pid = _validate_aad_component(provider_id, "provider_id")
    ver = _validate_aad_component(kek_version, "kek_version")
    return f"{owner_type}:{oid}:{pid}:{ver}".encode()


def _validate_api_key_plaintext(api_key: str) -> str:
    cleaned = api_key.strip()
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in cleaned):  # noqa: PLR2004
        msg = "API key must not contain control characters."
        raise ValueError(msg)
    if len(cleaned) < MIN_API_KEY_CHARS:
        msg = f"API key must be at least {MIN_API_KEY_CHARS} characters."
        raise ValueError(msg)
    if len(cleaned) > MAX_API_KEY_CHARS:
        msg = f"API key must be at most {MAX_API_KEY_CHARS} characters."
        raise ValueError(msg)
    return cleaned


def _extract_prefix_hint(cleaned_key: str) -> str:
    if len(cleaned_key) < _MIN_LEN_FOR_PREFIX_HINT:
        return ""
    window = cleaned_key[:_PREFIX_DELIM_SCAN_CHARS]
    sep_idx = max(window.rfind("-"), window.rfind("_"))
    if 1 <= sep_idx < len(window):
        return window[: sep_idx + 1]
    if len(cleaned_key) >= _MIN_LEN_FOR_GENERIC_PREFIX:
        return cleaned_key[:_GENERIC_PREFIX_CHARS]
    return ""


def compute_key_metadata(api_key: str, *, fingerprint_key: bytes) -> tuple[str, str, str]:
    """Compute (hmac_fingerprint, key_last4, key_prefix_hint) without exposing short keys."""
    if len(fingerprint_key) < MIN_SIGNING_KEY_BYTES:
        msg = f"BYOK_FINGERPRINT_KEY must be at least {MIN_SIGNING_KEY_BYTES} bytes."
        raise ValueError(msg)
    cleaned = api_key.strip()
    if not cleaned:
        msg = "API key must not be empty."
        raise ValueError(msg)
    fingerprint = hmac.new(fingerprint_key, cleaned.encode("utf-8"), hashlib.sha256).hexdigest()
    key_last4 = cleaned[-4:] if len(cleaned) >= MIN_API_KEY_CHARS else ""
    prefix_hint = _extract_prefix_hint(cleaned)
    return fingerprint, key_last4, prefix_hint


def format_masked_preview(key_prefix_hint: str, key_last4: str) -> str:
    """Format a safe non-secret masked preview string for API responses and UI cards."""
    if key_prefix_hint and key_last4:
        return f"{key_prefix_hint}{_MASK_GLYPHS}{key_last4}"
    if key_last4:
        return f"{_MASK_GLYPHS}{key_last4}"
    return _MASK_GLYPHS * 2


def _decode_b64_kek(version: str, raw_b64: str) -> bytes:
    try:
        decoded = base64.b64decode(raw_b64.strip(), validate=True)
    except (binascii.Error, ValueError) as exc:
        msg = f"BYOK_KEK_KEYS entry '{version}' is not valid base64."
        raise ValueError(msg) from exc
    if len(decoded) != AES_256_KEY_BYTES:
        msg = f"BYOK_KEK_KEYS entry '{version}' must decode to exactly {AES_256_KEY_BYTES} bytes."
        raise ValueError(msg)
    return decoded


def _check_dek_length(dek_buf: bytearray) -> None:
    if len(dek_buf) != DEK_BYTES:
        raise CredentialDecryptionError


class ByokKeyring:
    """Hardcoded AES-256-GCM envelope keyring with immutable AAD and KEK rotation."""

    def __init__(
        self,
        *,
        kek_keys: dict[str, bytes],
        active_kek_version: str,
        fingerprint_key: bytes,
    ) -> None:
        if not kek_keys:
            msg = "BYOK_KEK_KEYS must contain at least one key."
            raise ValueError(msg)
        validated_keks: dict[str, bytes] = {}
        for version, raw_key in kek_keys.items():
            clean_ver = _validate_aad_component(version, "kek_version")
            if len(raw_key) != AES_256_KEY_BYTES:
                msg = (
                    f"BYOK_KEK_KEYS entry '{clean_ver}' must be exactly {AES_256_KEY_BYTES} bytes."
                )
                raise ValueError(msg)
            validated_keks[clean_ver] = bytes(raw_key)

        clean_active = _validate_aad_component(active_kek_version, "BYOK_ACTIVE_KEK_VERSION")
        if clean_active not in validated_keks:
            msg = f"BYOK_ACTIVE_KEK_VERSION '{clean_active}' is not present in BYOK_KEK_KEYS."
            raise ValueError(msg)
        if len(fingerprint_key) < MIN_SIGNING_KEY_BYTES:
            msg = f"BYOK_FINGERPRINT_KEY must be at least {MIN_SIGNING_KEY_BYTES} bytes."
            raise ValueError(msg)

        self._keks = validated_keks
        self._active_version = clean_active
        self._fingerprint_key = bytes(fingerprint_key)

    def __repr__(self) -> str:
        return (
            f"ByokKeyring(active_version={self._active_version!r}, versions={sorted(self._keks)!r})"
        )

    @property
    def active_kek_version(self) -> str:
        return self._active_version

    @property
    def known_kek_versions(self) -> frozenset[str]:
        return frozenset(self._keks.keys())

    @classmethod
    def from_settings(cls, settings: Settings) -> ByokKeyring:
        decoded_keys = {
            version: _decode_b64_kek(version, secret.get_secret_value())
            for version, secret in settings.BYOK_KEK_KEYS.items()
        }
        return cls(
            kek_keys=decoded_keys,
            active_kek_version=settings.BYOK_ACTIVE_KEK_VERSION,
            fingerprint_key=settings.BYOK_FINGERPRINT_KEY.get_secret_value().encode("utf-8"),
        )

    def compute_fingerprint(self, api_key: str) -> str:
        fingerprint, _, _ = compute_key_metadata(api_key, fingerprint_key=self._fingerprint_key)
        return fingerprint

    def encrypt_api_key(
        self,
        plaintext_api_key: str,
        *,
        owner_type: CredentialOwnerType,
        owner_id: UUID | str,
        provider_id: str,
    ) -> EncryptedCredentialEnvelope:
        """Encrypt an API key with a fresh 32B DEK, distinct 12B nonces, and immutable AAD."""
        cleaned = _validate_api_key_plaintext(plaintext_api_key)
        kek_version = self._active_version
        aad = build_credential_aad(owner_type, owner_id, provider_id, kek_version)
        fingerprint, key_last4, prefix_hint = compute_key_metadata(
            cleaned, fingerprint_key=self._fingerprint_key
        )

        dek_buf = bytearray(secrets.token_bytes(DEK_BYTES))
        secret_buf = bytearray(cleaned.encode("utf-8"))
        try:
            dek_nonce = secrets.token_bytes(AES_GCM_NONCE_BYTES)
            secret_nonce = secrets.token_bytes(AES_GCM_NONCE_BYTES)
            encrypted_dek = AESGCM(self._keks[kek_version]).encrypt(dek_nonce, bytes(dek_buf), aad)
            encrypted_secret = AESGCM(bytes(dek_buf)).encrypt(secret_nonce, bytes(secret_buf), aad)
        finally:
            zero_bytearray(dek_buf)
            zero_bytearray(secret_buf)
            cleaned = ""

        return EncryptedCredentialEnvelope(
            encrypted_dek=encrypted_dek,
            dek_nonce=dek_nonce,
            encrypted_secret=encrypted_secret,
            secret_nonce=secret_nonce,
            kek_version=kek_version,
            hmac_fingerprint=fingerprint,
            key_last4=key_last4,
            key_prefix_hint=prefix_hint,
        )

    def _validate_envelope_inputs(
        self,
        *,
        encrypted_dek: bytes,
        dek_nonce: bytes,
        encrypted_secret: bytes,
        secret_nonce: bytes,
        kek_version: str,
    ) -> bytes:
        if (
            len(dek_nonce) != AES_GCM_NONCE_BYTES
            or len(secret_nonce) != AES_GCM_NONCE_BYTES
            or len(encrypted_dek) < DEK_BYTES + AES_GCM_TAG_BYTES
            or len(encrypted_secret) < AES_GCM_TAG_BYTES
        ):
            raise CredentialDecryptionError
        kek = self._keks.get(kek_version)
        if kek is None:
            raise CredentialDecryptionError
        return kek

    def decrypt_api_key_bytes(  # noqa: PLR0913 — explicit AAD-bound envelope arguments
        self,
        *,
        encrypted_dek: bytes,
        dek_nonce: bytes,
        encrypted_secret: bytes,
        secret_nonce: bytes,
        owner_type: CredentialOwnerType,
        owner_id: UUID | str,
        provider_id: str,
        kek_version: str,
    ) -> bytearray:
        """Decrypt an envelope into a caller-zeroed mutable bytearray using strict AAD."""
        dek_buf: bytearray | None = None
        try:
            kek = self._validate_envelope_inputs(
                encrypted_dek=encrypted_dek,
                dek_nonce=dek_nonce,
                encrypted_secret=encrypted_secret,
                secret_nonce=secret_nonce,
                kek_version=kek_version,
            )
            aad = build_credential_aad(owner_type, owner_id, provider_id, kek_version)
            dek_raw = AESGCM(kek).decrypt(dek_nonce, encrypted_dek, aad)
            dek_buf = bytearray(dek_raw)
            _check_dek_length(dek_buf)
            secret_raw = AESGCM(bytes(dek_buf)).decrypt(secret_nonce, encrypted_secret, aad)
            return bytearray(secret_raw)
        except CredentialDecryptionError:
            raise
        except (InvalidTag, KeyError, ValueError) as exc:
            raise CredentialDecryptionError from exc
        finally:
            if dek_buf is not None:
                zero_bytearray(dek_buf)

    def decrypt_api_key(  # noqa: PLR0913 — explicit AAD-bound envelope arguments
        self,
        *,
        encrypted_dek: bytes,
        dek_nonce: bytes,
        encrypted_secret: bytes,
        secret_nonce: bytes,
        owner_type: CredentialOwnerType,
        owner_id: UUID | str,
        provider_id: str,
        kek_version: str,
    ) -> str:
        """Decrypt an envelope to a transient str and zero its mutable buffer before returning."""
        plain_buf = self.decrypt_api_key_bytes(
            encrypted_dek=encrypted_dek,
            dek_nonce=dek_nonce,
            encrypted_secret=encrypted_secret,
            secret_nonce=secret_nonce,
            owner_type=owner_type,
            owner_id=owner_id,
            provider_id=provider_id,
            kek_version=kek_version,
        )
        try:
            return plain_buf.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise CredentialDecryptionError from exc
        finally:
            zero_bytearray(plain_buf)

    def rewrap_dek_to_active_kek(  # noqa: PLR0913 — explicit AAD-bound envelope arguments
        self,
        *,
        encrypted_dek: bytes,
        dek_nonce: bytes,
        encrypted_secret: bytes,
        secret_nonce: bytes,
        owner_type: CredentialOwnerType,
        owner_id: UUID | str,
        provider_id: str,
        kek_version: str,
    ) -> RewrappedCredentialEnvelope:
        """Rotate an envelope from an older KEK version to the active KEK version.

        Because kek_version is bound inside the AAD of BOTH encrypted_dek and encrypted_secret,
        rotation keeps the existing DEK bytes, re-wraps the DEK with a fresh dek_nonce under
        KEK[active] + new_aad, and re-authenticates encrypted_secret with a fresh secret_nonce
        under the same DEK + new_aad (preventing GCM nonce reuse). Plaintext bytes stay strictly
        inside a zeroed mutable bytearray — never decoded to str, never logged, never returned.
        """
        if kek_version == self._active_version:
            return RewrappedCredentialEnvelope(
                encrypted_dek=encrypted_dek,
                dek_nonce=dek_nonce,
                encrypted_secret=encrypted_secret,
                secret_nonce=secret_nonce,
                kek_version=kek_version,
                rotated=False,
            )

        dek_buf: bytearray | None = None
        plain_buf: bytearray | None = None
        try:
            old_kek = self._validate_envelope_inputs(
                encrypted_dek=encrypted_dek,
                dek_nonce=dek_nonce,
                encrypted_secret=encrypted_secret,
                secret_nonce=secret_nonce,
                kek_version=kek_version,
            )
            old_aad = build_credential_aad(owner_type, owner_id, provider_id, kek_version)
            new_version = self._active_version
            new_aad = build_credential_aad(owner_type, owner_id, provider_id, new_version)

            dek_buf = bytearray(AESGCM(old_kek).decrypt(dek_nonce, encrypted_dek, old_aad))
            _check_dek_length(dek_buf)
            plain_buf = bytearray(
                AESGCM(bytes(dek_buf)).decrypt(secret_nonce, encrypted_secret, old_aad)
            )

            new_dek_nonce = secrets.token_bytes(AES_GCM_NONCE_BYTES)
            new_secret_nonce = secrets.token_bytes(AES_GCM_NONCE_BYTES)
            new_encrypted_dek = AESGCM(self._keks[new_version]).encrypt(
                new_dek_nonce, bytes(dek_buf), new_aad
            )
            new_encrypted_secret = AESGCM(bytes(dek_buf)).encrypt(
                new_secret_nonce, bytes(plain_buf), new_aad
            )
            return RewrappedCredentialEnvelope(
                encrypted_dek=new_encrypted_dek,
                dek_nonce=new_dek_nonce,
                encrypted_secret=new_encrypted_secret,
                secret_nonce=new_secret_nonce,
                kek_version=new_version,
                rotated=True,
            )
        except CredentialDecryptionError:
            raise
        except (InvalidTag, KeyError, ValueError) as exc:
            raise CredentialDecryptionError from exc
        finally:
            if dek_buf is not None:
                zero_bytearray(dek_buf)
            if plain_buf is not None:
                zero_bytearray(plain_buf)
