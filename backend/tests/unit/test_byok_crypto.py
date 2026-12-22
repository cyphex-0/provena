from __future__ import annotations

import base64
import io
import json
import secrets
from uuid import uuid4

import pytest

from provena.core.config import Settings
from provena.core.logging import clear_registered_secrets, configure_logging
from provena.core.security import (
    AES_GCM_NONCE_BYTES,
    DEK_BYTES,
    ByokKeyring,
    CredentialDecryptionError,
    build_credential_aad,
    compute_key_metadata,
    format_masked_preview,
)


def _b64_key() -> str:
    return base64.b64encode(secrets.token_bytes(32)).decode("ascii")


def _make_settings(
    *, keys: dict[str, str], active_version: str, fp_key: str = "f" * 32
) -> Settings:
    return Settings(
        APP_ENV="test",
        DATABASE_URL="postgresql+asyncpg://u:p@localhost:5432/provena",
        DATABASE_URL_DIRECT="postgresql+asyncpg://u:p@localhost:5432/provena",
        STORAGE_BACKEND="local",
        LOCAL_STORAGE_PATH="data/storage",
        ASSET_URL_SIGNING_KEY="a" * 32,
        BYOK_KEK_KEYS=json.dumps(keys),
        BYOK_ACTIVE_KEK_VERSION=active_version,
        BYOK_FINGERPRINT_KEY=fp_key,
    )


@pytest.mark.unit
def test_encrypt_decrypt_roundtrip_and_unique_dek_and_nonces() -> None:
    keyring = ByokKeyring.from_settings(
        _make_settings(keys={"v1": _b64_key()}, active_version="v1")
    )
    owner_id = uuid4()
    sample_key = "sk-fake-test-secret-0123456789"

    env1 = keyring.encrypt_api_key(
        sample_key, owner_type="user", owner_id=owner_id, provider_id="openai"
    )
    env2 = keyring.encrypt_api_key(
        sample_key, owner_type="user", owner_id=owner_id, provider_id="openai"
    )

    assert env1.kek_version == "v1"
    assert len(env1.dek_nonce) == AES_GCM_NONCE_BYTES
    assert len(env1.secret_nonce) == AES_GCM_NONCE_BYTES
    assert env1.dek_nonce != env1.secret_nonce
    assert env1.dek_nonce != env2.dek_nonce
    assert env1.secret_nonce != env2.secret_nonce
    assert env1.encrypted_dek != env2.encrypted_dek
    assert env1.encrypted_secret != env2.encrypted_secret
    assert len(env1.encrypted_dek) == DEK_BYTES + 16
    assert sample_key.encode("utf-8") not in env1.encrypted_secret
    assert sample_key.encode("utf-8") not in env1.encrypted_dek
    assert env1.hmac_fingerprint == env2.hmac_fingerprint
    assert env1.key_last4 == "6789"
    assert "0123456789" not in repr(env1)
    assert "ByokKeyring(" in repr(keyring)

    decrypted = keyring.decrypt_api_key(
        encrypted_dek=env1.encrypted_dek,
        dek_nonce=env1.dek_nonce,
        encrypted_secret=env1.encrypted_secret,
        secret_nonce=env1.secret_nonce,
        owner_type="user",
        owner_id=owner_id,
        provider_id="openai",
        kek_version=env1.kek_version,
    )
    assert decrypted == sample_key


@pytest.mark.unit
def test_aad_blocks_cross_user_cross_session_cross_provider_and_version_swaps() -> None:
    keyring = ByokKeyring.from_settings(
        _make_settings(keys={"v1": _b64_key(), "v2": _b64_key()}, active_version="v1")
    )
    user_a = uuid4()
    user_b = uuid4()
    sess_a = uuid4()
    sess_b = uuid4()

    env_a = keyring.encrypt_api_key(
        "fake-provider-key-aaaa", owner_type="user", owner_id=user_a, provider_id="openrouter"
    )
    env_b = keyring.encrypt_api_key(
        "fake-provider-key-bbbb", owner_type="user", owner_id=user_b, provider_id="openrouter"
    )
    env_sess_a = keyring.encrypt_api_key(
        "fake-session-key-1111", owner_type="session", owner_id=sess_a, provider_id="groq"
    )

    # Cross-user full row swap
    with pytest.raises(CredentialDecryptionError, match=r"Credential decryption failed\."):
        keyring.decrypt_api_key(
            encrypted_dek=env_a.encrypted_dek,
            dek_nonce=env_a.dek_nonce,
            encrypted_secret=env_a.encrypted_secret,
            secret_nonce=env_a.secret_nonce,
            owner_type="user",
            owner_id=user_b,
            provider_id="openrouter",
            kek_version=env_a.kek_version,
        )

    # Cross-user ciphertext-only swap (keeps user B's DEK)
    with pytest.raises(CredentialDecryptionError, match=r"Credential decryption failed\."):
        keyring.decrypt_api_key(
            encrypted_dek=env_b.encrypted_dek,
            dek_nonce=env_b.dek_nonce,
            encrypted_secret=env_a.encrypted_secret,
            secret_nonce=env_a.secret_nonce,
            owner_type="user",
            owner_id=user_b,
            provider_id="openrouter",
            kek_version=env_b.kek_version,
        )

    # Cross-user DEK-only swap (keeps user B's ciphertext)
    with pytest.raises(CredentialDecryptionError, match=r"Credential decryption failed\."):
        keyring.decrypt_api_key(
            encrypted_dek=env_a.encrypted_dek,
            dek_nonce=env_a.dek_nonce,
            encrypted_secret=env_b.encrypted_secret,
            secret_nonce=env_b.secret_nonce,
            owner_type="user",
            owner_id=user_b,
            provider_id="openrouter",
            kek_version=env_b.kek_version,
        )

    # Cross-session swap
    with pytest.raises(CredentialDecryptionError, match=r"Credential decryption failed\."):
        keyring.decrypt_api_key(
            encrypted_dek=env_sess_a.encrypted_dek,
            dek_nonce=env_sess_a.dek_nonce,
            encrypted_secret=env_sess_a.encrypted_secret,
            secret_nonce=env_sess_a.secret_nonce,
            owner_type="session",
            owner_id=sess_b,
            provider_id="groq",
            kek_version=env_sess_a.kek_version,
        )

    # Cross-owner-type swap (session -> user with same UUID)
    with pytest.raises(CredentialDecryptionError, match=r"Credential decryption failed\."):
        keyring.decrypt_api_key(
            encrypted_dek=env_sess_a.encrypted_dek,
            dek_nonce=env_sess_a.dek_nonce,
            encrypted_secret=env_sess_a.encrypted_secret,
            secret_nonce=env_sess_a.secret_nonce,
            owner_type="user",
            owner_id=sess_a,
            provider_id="groq",
            kek_version=env_sess_a.kek_version,
        )

    # Cross-provider swap
    with pytest.raises(CredentialDecryptionError, match=r"Credential decryption failed\."):
        keyring.decrypt_api_key(
            encrypted_dek=env_a.encrypted_dek,
            dek_nonce=env_a.dek_nonce,
            encrypted_secret=env_a.encrypted_secret,
            secret_nonce=env_a.secret_nonce,
            owner_type="user",
            owner_id=user_a,
            provider_id="groq",
            kek_version=env_a.kek_version,
        )

    # Tampered kek_version
    with pytest.raises(CredentialDecryptionError, match=r"Credential decryption failed\."):
        keyring.decrypt_api_key(
            encrypted_dek=env_a.encrypted_dek,
            dek_nonce=env_a.dek_nonce,
            encrypted_secret=env_a.encrypted_secret,
            secret_nonce=env_a.secret_nonce,
            owner_type="user",
            owner_id=user_a,
            provider_id="openrouter",
            kek_version="v2",
        )

    # Missing kek_version returns the exact same uniform error
    with pytest.raises(CredentialDecryptionError, match=r"Credential decryption failed\."):
        keyring.decrypt_api_key(
            encrypted_dek=env_a.encrypted_dek,
            dek_nonce=env_a.dek_nonce,
            encrypted_secret=env_a.encrypted_secret,
            secret_nonce=env_a.secret_nonce,
            owner_type="user",
            owner_id=user_a,
            provider_id="openrouter",
            kek_version="v99",
        )

    # Invalid nonce length returns the exact same uniform error
    with pytest.raises(CredentialDecryptionError, match=r"Credential decryption failed\."):
        keyring.decrypt_api_key(
            encrypted_dek=env_a.encrypted_dek,
            dek_nonce=b"\x00" * 8,
            encrypted_secret=env_a.encrypted_secret,
            secret_nonce=env_a.secret_nonce,
            owner_type="user",
            owner_id=user_a,
            provider_id="openrouter",
            kek_version="v1",
        )


@pytest.mark.unit
def test_aad_validation_and_key_metadata_guards() -> None:
    uid = uuid4()
    assert build_credential_aad("user", uid, "openai", "v1") == f"user:{uid}:openai:v1".encode()

    with pytest.raises(ValueError, match="owner_type"):
        build_credential_aad("admin", uid, "openai", "v1")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="colon"):
        build_credential_aad("user", uid, "bad:provider", "v1")
    with pytest.raises(ValueError, match="colon"):
        build_credential_aad("user", uid, "openai", "v1:extra")
    with pytest.raises(ValueError, match="colon"):
        build_credential_aad("user", "bad:id", "openai", "v1")
    with pytest.raises(ValueError, match="empty"):
        build_credential_aad("user", uid, "   ", "v1")

    fp1, last4, prefix = compute_key_metadata("sk-or-v1-abcdef123456", fingerprint_key=b"f" * 32)
    fp2, _, _ = compute_key_metadata("sk-or-v1-abcdef123456", fingerprint_key=b"g" * 32)
    assert fp1 != fp2
    assert len(fp1) == 64
    assert last4 == "3456"
    assert prefix == "sk-or-"
    assert format_masked_preview(prefix, last4) == "sk-or-••••3456"
    assert format_masked_preview("", "3456") == "••••3456"
    assert format_masked_preview("", "") == "••••••••"

    # Short key metadata never leaks whole key
    _, short_last4, short_prefix = compute_key_metadata("abcd", fingerprint_key=b"f" * 32)
    assert short_last4 == ""
    assert short_prefix == ""
    assert format_masked_preview(short_prefix, short_last4) == "••••••••"

    # Encryption rejects too-short and control-char API keys
    keyring = ByokKeyring.from_settings(
        _make_settings(keys={"v1": _b64_key()}, active_version="v1")
    )
    with pytest.raises(ValueError, match="at least"):
        keyring.encrypt_api_key("short", owner_type="user", owner_id=uid, provider_id="openai")
    with pytest.raises(ValueError, match="control"):
        keyring.encrypt_api_key(
            "sk-valid-key\n1234", owner_type="user", owner_id=uid, provider_id="openai"
        )


@pytest.mark.unit
def test_kek_rotation_v1_to_v2_rewraps_without_logging_plaintext() -> None:
    clear_registered_secrets()
    log_buf = io.StringIO()
    configure_logging(stream=log_buf)

    k1 = _b64_key()
    k2 = _b64_key()
    owner_id = uuid4()
    sample_key = "fake-rotation-secret-987654"

    ring_v1 = ByokKeyring.from_settings(_make_settings(keys={"v1": k1}, active_version="v1"))
    env_v1 = ring_v1.encrypt_api_key(
        sample_key, owner_type="user", owner_id=owner_id, provider_id="anthropic"
    )

    ring_v1_v2 = ByokKeyring.from_settings(
        _make_settings(keys={"v1": k1, "v2": k2}, active_version="v2")
    )
    # Legacy v1 still decrypts seamlessly during rotation window
    assert (
        ring_v1_v2.decrypt_api_key(
            encrypted_dek=env_v1.encrypted_dek,
            dek_nonce=env_v1.dek_nonce,
            encrypted_secret=env_v1.encrypted_secret,
            secret_nonce=env_v1.secret_nonce,
            owner_type="user",
            owner_id=owner_id,
            provider_id="anthropic",
            kek_version="v1",
        )
        == sample_key
    )

    rewrapped = ring_v1_v2.rewrap_dek_to_active_kek(
        encrypted_dek=env_v1.encrypted_dek,
        dek_nonce=env_v1.dek_nonce,
        encrypted_secret=env_v1.encrypted_secret,
        secret_nonce=env_v1.secret_nonce,
        owner_type="user",
        owner_id=owner_id,
        provider_id="anthropic",
        kek_version="v1",
    )
    assert rewrapped.rotated is True
    assert rewrapped.kek_version == "v2"
    assert rewrapped.dek_nonce != env_v1.dek_nonce
    # Fresh secret_nonce prevents GCM nonce reuse with the same DEK
    assert rewrapped.secret_nonce != env_v1.secret_nonce
    assert rewrapped.encrypted_dek != env_v1.encrypted_dek

    # Decrypt succeeds strictly with v2-only keyring (v1 retired)
    ring_v2_only = ByokKeyring.from_settings(_make_settings(keys={"v2": k2}, active_version="v2"))
    assert (
        ring_v2_only.decrypt_api_key(
            encrypted_dek=rewrapped.encrypted_dek,
            dek_nonce=rewrapped.dek_nonce,
            encrypted_secret=rewrapped.encrypted_secret,
            secret_nonce=rewrapped.secret_nonce,
            owner_type="user",
            owner_id=owner_id,
            provider_id="anthropic",
            kek_version=rewrapped.kek_version,
        )
        == sample_key
    )

    # Idempotent when already on active KEK version
    noop = ring_v2_only.rewrap_dek_to_active_kek(
        encrypted_dek=rewrapped.encrypted_dek,
        dek_nonce=rewrapped.dek_nonce,
        encrypted_secret=rewrapped.encrypted_secret,
        secret_nonce=rewrapped.secret_nonce,
        owner_type="user",
        owner_id=owner_id,
        provider_id="anthropic",
        kek_version="v2",
    )
    assert noop.rotated is False
    assert noop.encrypted_dek == rewrapped.encrypted_dek
    assert noop.encrypted_secret == rewrapped.encrypted_secret

    assert sample_key not in log_buf.getvalue()
