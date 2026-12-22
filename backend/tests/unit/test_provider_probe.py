from __future__ import annotations

import base64
import io
import json
import secrets
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest

from provena.core.config import Settings
from provena.core.errors import SSRFBlockedError
from provena.core.logging import clear_registered_secrets, configure_logging
from provena.core.security import ByokKeyring, CredentialOwner
from provena.providers.catalog import load_catalog_service
from provena.providers.credentials import (
    build_auth_headers,
    probe_provider_connection,
    validate_custom_base_url,
)


def _make_settings(*, allow_http: bool = False, allow_private: bool = False) -> Settings:
    return Settings(
        APP_ENV="test",
        DATABASE_URL="postgresql+asyncpg://u:p@localhost:5432/provena",
        DATABASE_URL_DIRECT="postgresql+asyncpg://u:p@localhost:5432/provena",
        STORAGE_BACKEND="local",
        LOCAL_STORAGE_PATH="data/storage",
        ASSET_URL_SIGNING_KEY="a" * 32,
        BYOK_KEK_KEYS=json.dumps({"v1": base64.b64encode(secrets.token_bytes(32)).decode("ascii")}),
        BYOK_ACTIVE_KEK_VERSION="v1",
        BYOK_FINGERPRINT_KEY="f" * 32,
        ALLOW_HTTP_CUSTOM_ENDPOINTS=allow_http,
        ALLOW_PRIVATE_CUSTOM_ENDPOINTS=allow_private,
    )


def _fake_session() -> AsyncMock:
    session = AsyncMock()
    session.in_transaction = lambda: False
    return session


@pytest.mark.unit
@pytest.mark.parametrize(
    "blocked_url",
    [
        "http://169.254.169.254/v1",
        "https://169.254.169.254/v1",
        "http://127.0.0.1:8080/v1",
        "https://127.0.0.1/v1",
        "http://[::1]/v1",
        "http://[::ffff:127.0.0.1]/v1",
        "https://[::ffff:127.0.0.1]/v1",
        "https://localhost/v1",
        "https://sub.localhost/v1",
        "https://10.0.0.1/v1",
        "https://192.168.1.5/v1",
    ],
)
def test_validate_custom_base_url_blocks_ssrf_targets(blocked_url: str) -> None:
    settings = _make_settings(allow_http=False, allow_private=False)
    with pytest.raises(SSRFBlockedError):
        validate_custom_base_url(blocked_url, settings=settings)

    # Even with ALLOW_HTTP=true, metadata/loopback/mapped IPv6/localhost stay blocked
    settings_http = _make_settings(allow_http=True, allow_private=False)
    with pytest.raises(SSRFBlockedError):
        validate_custom_base_url(blocked_url, settings=settings_http)


@pytest.mark.unit
def test_auth_header_modes_never_put_keys_in_query() -> None:
    catalog = load_catalog_service(_make_settings())
    gemini = catalog.require_provider("gemini")
    anthropic = catalog.require_provider("anthropic")
    openai = catalog.require_provider("openai")

    assert build_auth_headers(gemini, "g-key-123") == {"x-goog-api-key": "g-key-123"}
    assert build_auth_headers(anthropic, "a-key-123") == {
        "x-api-key": "a-key-123",
        "anthropic-version": "2023-06-01",
    }
    assert build_auth_headers(openai, "o-key-123") == {"Authorization": "Bearer o-key-123"}


@pytest.mark.unit
async def test_probe_normalizes_status_codes_and_never_leaks_keys_or_headers() -> None:
    clear_registered_secrets()
    log_buf = io.StringIO()
    configure_logging(stream=log_buf)

    settings = _make_settings()
    catalog = load_catalog_service(settings)
    keyring = ByokKeyring.from_settings(settings)
    owner = CredentialOwner("user", uuid4())
    sample_key = "fake-probe-secret-abcdef1234"

    # 1. Success (200) and verify Gemini sends header not ?key=
    captured_requests: list[httpx.Request] = []

    def ok_handler(request: httpx.Request) -> httpx.Response:
        captured_requests.append(request)
        return httpx.Response(
            200,
            headers={"x-upstream-leak": "do-not-expose"},
            json={"models": []},
        )

    ok_res = await probe_provider_connection(
        _fake_session(),
        owner=owner,
        provider_id="gemini",
        api_key=sample_key,
        custom_base_url=None,
        catalog=catalog,
        keyring=keyring,
        settings=settings,
        http_transport=httpx.MockTransport(ok_handler),
    )
    assert ok_res.ok is True
    assert ok_res.error_code is None
    assert ok_res.latency_ms >= 0
    assert captured_requests[0].headers["x-goog-api-key"] == sample_key
    assert "key=" not in str(captured_requests[0].url)

    # 2. Upstream 401 -> normalized PROVIDER_AUTH_FAILED (never echoes secret or header)
    def auth_fail_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            401,
            headers={"www-authenticate": f"Bearer {sample_key}"},
            text=f"bad key {sample_key}",
        )

    auth_res = await probe_provider_connection(
        _fake_session(),
        owner=owner,
        provider_id="openai",
        api_key=sample_key,
        custom_base_url=None,
        catalog=catalog,
        keyring=keyring,
        settings=settings,
        http_transport=httpx.MockTransport(auth_fail_handler),
    )
    assert auth_res.ok is False
    assert auth_res.error_code == "PROVIDER_AUTH_FAILED"
    assert sample_key not in (auth_res.error_message or "")
    assert "www-authenticate" not in (auth_res.error_message or "").lower()

    # 3. Upstream 429 -> ALL_PROVIDERS_RATE_LIMITED
    rl_res = await probe_provider_connection(
        _fake_session(),
        owner=owner,
        provider_id="openai",
        api_key=sample_key,
        custom_base_url=None,
        catalog=catalog,
        keyring=keyring,
        settings=settings,
        http_transport=httpx.MockTransport(lambda _r: httpx.Response(429, text="rate limit")),
    )
    assert rl_res.ok is False
    assert rl_res.error_code == "ALL_PROVIDERS_RATE_LIMITED"

    # 4. Timeout -> PROVIDER_TIMEOUT
    def timeout_handler(_request: httpx.Request) -> httpx.Response:
        msg = "timed out"
        raise httpx.ReadTimeout(msg)

    to_res = await probe_provider_connection(
        _fake_session(),
        owner=owner,
        provider_id="openai",
        api_key=sample_key,
        custom_base_url=None,
        catalog=catalog,
        keyring=keyring,
        settings=settings,
        http_transport=httpx.MockTransport(timeout_handler),
    )
    assert to_res.ok is False
    assert to_res.error_code == "PROVIDER_TIMEOUT"

    # 5. Redirect / DNS resolving to metadata IP blocked with SSRF_BLOCKED
    async def meta_resolver(_host: str, _port: int) -> list[str]:
        return ["169.254.169.254"]

    ssrf_dns_res = await probe_provider_connection(
        _fake_session(),
        owner=owner,
        provider_id="custom_openai",
        api_key=sample_key,
        custom_base_url="https://rebind.example/v1",
        catalog=catalog,
        keyring=keyring,
        settings=settings,
        resolver=meta_resolver,
    )
    assert ssrf_dns_res.ok is False
    assert ssrf_dns_res.error_code == "SSRF_BLOCKED"

    # 6. Provider without models_path (jina) fails cleanly with VALIDATION_ERROR
    jina_res = await probe_provider_connection(
        _fake_session(),
        owner=owner,
        provider_id="jina",
        api_key=sample_key,
        custom_base_url=None,
        catalog=catalog,
        keyring=keyring,
        settings=settings,
    )
    assert jina_res.ok is False
    assert jina_res.error_code == "VALIDATION_ERROR"

    assert sample_key not in log_buf.getvalue()
