from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from pydantic import BaseModel

from provena.core.errors import (
    ERROR_HTTP_STATUS,
    AllProvidersRateLimitedError,
    DemoQuotaExhaustedError,
    ErrorCode,
    ErrorEnvelope,
    ProvenaError,
    ProviderAuthFailedError,
    SSRFBlockedError,
    VersionConflictError,
    register_exception_handlers,
    serialize_error,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
SSE_SCHEMA_PATH = REPO_ROOT / "contracts" / "sse-events.schema.json"


@pytest.mark.unit
def test_error_codes_match_sse_schema_24_verbatim() -> None:
    schema = json.loads(SSE_SCHEMA_PATH.read_text(encoding="utf-8"))
    contract_codes = schema["$defs"]["error_code"]["enum"]
    assert len(contract_codes) == 24
    assert [code.value for code in ErrorCode] == contract_codes
    assert set(ERROR_HTTP_STATUS.keys()) == set(ErrorCode)


@pytest.mark.unit
def test_provider_auth_failed_is_502_never_401() -> None:
    exc = ProviderAuthFailedError("Upstream rejected key.")
    status, headers, env = serialize_error(exc, request_id="req-abc")
    assert status == 502
    assert env.code == ErrorCode.PROVIDER_AUTH_FAILED
    assert headers["X-Request-ID"] == "req-abc"

    with pytest.raises(ValueError, match="401"):
        ProviderAuthFailedError("Bad override", status_code=401)


@pytest.mark.unit
def test_retry_after_header_and_details_serialized() -> None:
    exc = AllProvidersRateLimitedError(retry_after_seconds=42)
    status, headers, env = serialize_error(exc, request_id="req-rl")
    assert status == 429
    assert headers["Retry-After"] == "42"
    assert env.retry_after_seconds == 42
    assert env.code == ErrorCode.ALL_PROVIDERS_RATE_LIMITED

    conflict = VersionConflictError(
        "Same filename exists.",
        details={"matched_document_id": "11111111-1111-1111-1111-111111111111"},
    )
    c_status, _, c_env = serialize_error(conflict, request_id="req-vc")
    assert c_status == 409
    assert c_env.details == {"matched_document_id": "11111111-1111-1111-1111-111111111111"}


@pytest.mark.unit
def test_unexpected_exception_returns_sanitized_internal_error() -> None:
    leaked = "sk-ant-api03-1234567890abcdef1234567890"
    status, headers, env = serialize_error(
        RuntimeError(f"boom with {leaked} at /app/secret.py"),
        request_id="req-boom",
    )
    assert status == 500
    assert env.code == ErrorCode.INTERNAL_ERROR
    assert env.request_id == "req-boom"
    assert headers["X-Request-ID"] == "req-boom"
    assert leaked not in env.message
    assert "secret.py" not in env.message
    assert "RuntimeError" not in env.message


@pytest.mark.unit
def test_provena_error_message_and_details_are_secret_scrubbed() -> None:
    exc = SSRFBlockedError(
        "Blocked Bearer supersecretvalue123456",
        details={"Authorization": "Bearer supersecretvalue123456", "safe": "yes"},
    )
    _, _, env = serialize_error(exc, request_id="req-ssrf")
    assert "supersecretvalue123456" not in env.message
    assert "supersecretvalue123456" not in json.dumps(env.details)
    assert isinstance(env, ErrorEnvelope)


@pytest.mark.unit
async def test_fastapi_exception_handlers_serialize_all_cases() -> None:
    app = FastAPI()
    register_exception_handlers(app)

    class Payload(BaseModel):
        count: int

    @app.get("/quota")
    async def quota() -> dict[str, str]:
        raise DemoQuotaExhaustedError(retry_after_seconds=3600)

    @app.get("/boom")
    async def boom() -> dict[str, str]:
        msg = "internal crash details sk-1234567890abcdef123456"
        raise RuntimeError(msg)

    @app.get("/disabled")
    async def disabled() -> dict[str, str]:
        msg = "Wakeup disabled."
        raise ProvenaError(
            msg,
            code=ErrorCode.INTERNAL_ERROR,
            status_code=503,
        )

    @app.post("/validate")
    async def validate(body: Payload) -> dict[str, int]:
        return {"count": body.count}

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://testserver",
    ) as client:
        r_quota = await client.get("/quota", headers={"X-Request-ID": "req-1"})
        assert r_quota.status_code == 429
        assert r_quota.headers["Retry-After"] == "3600"
        assert r_quota.headers["X-Request-ID"] == "req-1"
        assert r_quota.json()["code"] == "DEMO_QUOTA_EXHAUSTED"

        r_boom = await client.get("/boom")
        assert r_boom.status_code == 500
        assert r_boom.json()["code"] == "INTERNAL_ERROR"
        assert "sk-1234567890abcdef123456" not in r_boom.text

        r_disabled = await client.get("/disabled")
        assert r_disabled.status_code == 503
        assert r_disabled.json()["code"] == "INTERNAL_ERROR"

        r_val = await client.post("/validate", json={"count": "bad"})
        assert r_val.status_code == 422
        assert r_val.json()["code"] == "VALIDATION_ERROR"
        assert r_val.json()["details"] is not None
