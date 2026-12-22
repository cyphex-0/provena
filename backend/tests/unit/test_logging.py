from __future__ import annotations

import base64
import io
import json
import secrets

import pytest
import structlog

from provena.core.config import Settings
from provena.core.logging import (
    REDACTED,
    bind_log_context,
    clear_log_context,
    clear_registered_secrets,
    configure_logging,
    redact_text,
    redact_value,
    register_env_secrets,
    registered_secret,
)


def setup_function() -> None:
    clear_log_context()
    clear_registered_secrets()


def teardown_function() -> None:
    clear_log_context()
    clear_registered_secrets()


@pytest.mark.unit
def test_structured_json_attaches_correlation_context() -> None:
    buf = io.StringIO()
    configure_logging("INFO", stream=buf)
    bind_log_context(
        request_id="req-123",
        workspace_id="ws-456",
        job_id="job-789",
        provider_id="openrouter",
    )
    logger = structlog.get_logger("provena.test")
    logger.info("hello_world", page_number=4)

    payload = json.loads(buf.getvalue().strip())
    assert payload["event"] == "hello_world"
    assert payload["request_id"] == "req-123"
    assert payload["workspace_id"] == "ws-456"
    assert payload["job_id"] == "job-789"
    assert payload["provider_id"] == "openrouter"
    assert payload["page_number"] == 4


@pytest.mark.unit
def test_recursive_secret_redaction_across_nested_containers() -> None:
    dyn_secret = "custom-decrypted-byok-secret-xyz-999"  # noqa: S105
    with registered_secret(dyn_secret):
        sample = {
            "headers": {
                "Authorization": "Bearer eyJhbGciOiJIUzI1NiJ9.secret.sig",
                "x-api-key": "raw-api-key-value",
                "x-goog-api-key": "AIzaSyFakeKey1234567890abcdef",
                "X-Internal-Wakeup-Token": "wakeup-token-12345",
                "Cookie": "session=abcdef123456",
                "Content-Type": "application/json",
            },
            "nested_list": [
                {"note": f"leaked {dyn_secret} inside string"},
                ("url https://example.test/doc?sig=deadbeef&X-Amz-Signature=cafebabe",),
                {"dsn postgresql+asyncpg://provena:s3cr3tpw@db.internal:5432/provena"},
            ],
            "provider_tokens": [
                "sk-or-v1-1234567890abcdef1234567890",
                "sk-ant-api03-1234567890abcdef1234567890",
                "gsk_1234567890abcdef1234567890",
                "jina_1234567890abcdef1234567890",
                "cfut_1234567890abcdef1234567890",
            ],
            "safe_field": "BRPD-14",
        }
        redacted = redact_value(sample)

    rendered = json.dumps(
        redacted, default=lambda obj: sorted(obj) if isinstance(obj, set) else str(obj)
    )
    assert dyn_secret not in rendered
    assert "eyJhbGciOiJIUzI1NiJ9.secret.sig" not in rendered
    assert "raw-api-key-value" not in rendered
    assert "AIzaSyFakeKey1234567890abcdef" not in rendered
    assert "wakeup-token-12345" not in rendered
    assert "session=abcdef123456" not in rendered
    assert "deadbeef" not in rendered
    assert "cafebabe" not in rendered
    assert "s3cr3tpw" not in rendered
    assert "sk-or-v1-1234567890abcdef1234567890" not in rendered
    assert "sk-ant-api03-1234567890abcdef1234567890" not in rendered
    assert "gsk_1234567890abcdef1234567890" not in rendered
    assert "jina_1234567890abcdef1234567890" not in rendered
    assert "cfut_1234567890abcdef1234567890" not in rendered
    assert redacted["headers"]["Content-Type"] == "application/json"
    assert redacted["safe_field"] == "BRPD-14"


def _raise_with_secret(secret: str) -> None:
    msg = f"upstream rejected Bearer {secret}"
    raise RuntimeError(msg)


@pytest.mark.unit
def test_exception_traceback_redaction_in_structlog_output() -> None:
    buf = io.StringIO()
    configure_logging("ERROR", stream=buf)
    logger = structlog.get_logger("provena.test")
    secret = "ephemeral-secret-for-traceback-check-9876"  # noqa: S105

    with registered_secret(secret):
        try:
            _raise_with_secret(secret)
        except RuntimeError:
            logger.exception("provider_call_failed")

    raw_line = buf.getvalue().strip()
    assert secret not in raw_line
    parsed = json.loads(raw_line)
    assert REDACTED in parsed["exception"]


@pytest.mark.unit
def test_registered_secret_refcount_cleanup_and_cycles() -> None:
    token = "nested-refcounted-secret-abcdef"  # noqa: S105
    with registered_secret(token):
        with registered_secret(token):
            assert token not in redact_text(f"val={token}")
        assert token not in redact_text(f"val={token}")
    assert token in redact_text(f"val={token}")

    cyclic: dict[str, object] = {"safe": "ok"}
    cyclic["self"] = cyclic
    result = redact_value(cyclic)
    assert result["safe"] == "ok"


@pytest.mark.unit
def test_register_env_secrets_handles_binary_kek_without_utf8_decode() -> None:
    # Non-UTF-8 arbitrary 32 bytes that would raise UnicodeDecodeError if decoded as UTF-8.
    raw_kek = bytes(range(224, 256))
    kek_b64 = base64.b64encode(raw_kek).decode("ascii")
    kek_hex = raw_kek.hex()
    fp_key = secrets.token_urlsafe(32)
    signing_key = secrets.token_urlsafe(32)
    db_pass = "UltraSecretDbPass999"  # noqa: S105

    settings = Settings(
        DATABASE_URL=f"postgresql+asyncpg://provena:{db_pass}@localhost:5432/provena",
        DATABASE_URL_DIRECT=f"postgresql+asyncpg://provena:{db_pass}@localhost:5432/provena",
        STORAGE_BACKEND="local",
        ASSET_URL_SIGNING_KEY=signing_key,
        BYOK_KEK_KEYS=json.dumps({"v1": kek_b64}),
        BYOK_ACTIVE_KEK_VERSION="v1",
        BYOK_FINGERPRINT_KEY=fp_key,
        SYSTEM_GEMINI_API_KEY="AIzaSyEnvRegisteredKey1234567890",
    )

    # Must not raise UnicodeDecodeError on raw binary AES key bytes.
    register_env_secrets(settings)

    assert kek_b64 not in redact_text(f"kek={kek_b64}")
    assert kek_hex not in redact_text(f"hex={kek_hex}")
    assert fp_key not in redact_text(f"fp={fp_key}")
    assert signing_key not in redact_text(f"sig={signing_key}")
    assert db_pass not in redact_text(f"pass={db_pass}")
    assert "AIzaSyEnvRegisteredKey1234567890" not in redact_text(
        "k=AIzaSyEnvRegisteredKey1234567890"
    )
