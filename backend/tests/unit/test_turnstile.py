from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from provena.auth.turnstile import TurnstileVerifier
from provena.core.errors import TurnstileFailedError, TurnstileRequiredError

pytestmark = pytest.mark.unit

TEST_SECRET = "turnstile-test-secret-0123456789"  # noqa: S105
TEST_TOKEN = "cf-turnstile-token-abc123"  # noqa: S105


def _mock_transport(handler: Any) -> httpx.MockTransport:
    return httpx.MockTransport(handler)


async def test_turnstile_off_mode_bypasses_without_token_or_secret() -> None:
    called = False

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal called
        called = True
        return httpx.Response(200, json={"success": True})

    verifier = TurnstileVerifier(
        mode="off",
        secret_key=None,
        transport=_mock_transport(handler),
    )
    allowed = await verifier.verify(token=None, remote_ip="203.0.113.10")
    assert allowed is True
    assert called is False


@pytest.mark.parametrize(
    ("is_cached_starter", "has_byok"),
    [(True, False), (False, True), (True, True)],
)
async def test_turnstile_optional_bypasses_cached_starter_and_byok(
    is_cached_starter: bool,  # noqa: FBT001
    has_byok: bool,  # noqa: FBT001
) -> None:
    called = False

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal called
        called = True
        return httpx.Response(200, json={"success": False})

    verifier = TurnstileVerifier(
        mode="optional",
        secret_key=TEST_SECRET,
        transport=_mock_transport(handler),
    )
    allowed = await verifier.verify(
        token=None,
        remote_ip="203.0.113.10",
        is_cached_starter=is_cached_starter,
        has_byok=has_byok,
    )
    assert allowed is True
    assert called is False


@pytest.mark.parametrize("bad_token", [None, "", "   \t\n"])
async def test_turnstile_optional_requires_non_empty_token(bad_token: str | None) -> None:
    verifier = TurnstileVerifier(
        mode="optional",
        secret_key=TEST_SECRET,
        transport=_mock_transport(lambda _req: httpx.Response(200, json={"success": True})),
    )
    with pytest.raises(TurnstileRequiredError) as exc_info:
        await verifier.verify(token=bad_token, remote_ip="203.0.113.10")
    assert exc_info.value.status_code == 403
    assert exc_info.value.code == "TURNSTILE_REQUIRED"


async def test_turnstile_optional_fails_closed_when_secret_missing() -> None:
    verifier = TurnstileVerifier(
        mode="optional",
        secret_key="   ",  # noqa: S106
        transport=_mock_transport(lambda _req: httpx.Response(200, json={"success": True})),
    )
    with pytest.raises(TurnstileFailedError) as exc_info:
        await verifier.verify(token=TEST_TOKEN, remote_ip="203.0.113.10")
    assert exc_info.value.status_code == 403
    assert exc_info.value.code == "TURNSTILE_FAILED"


async def test_turnstile_optional_rejects_oversized_token_without_network() -> None:
    called = False

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal called
        called = True
        return httpx.Response(200, json={"success": True})

    verifier = TurnstileVerifier(
        mode="optional",
        secret_key=TEST_SECRET,
        transport=_mock_transport(handler),
    )
    with pytest.raises(TurnstileFailedError):
        await verifier.verify(token="x" * 2049, remote_ip=None)
    assert called is False


async def test_turnstile_optional_verifies_form_payload_and_returns_true() -> None:
    captured: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["method"] = request.method
        captured["url"] = str(request.url)
        captured["body"] = request.content.decode("utf-8")
        return httpx.Response(
            200,
            json={
                "success": True,
                "hostname": "demo.provena.example",
                "action": "demo_query",
            },
        )

    verifier = TurnstileVerifier(
        mode="optional",
        secret_key=TEST_SECRET,
        expected_hostname="demo.provena.example",
        expected_action="demo_query",
        transport=_mock_transport(handler),
    )
    assert await verifier.verify(token=TEST_TOKEN, remote_ip="203.0.113.42") is True
    assert captured["method"] == "POST"
    assert f"secret={TEST_SECRET}" in captured["body"]
    assert f"response={TEST_TOKEN}" in captured["body"]
    assert "remoteip=203.0.113.42" in captured["body"]


async def test_turnstile_omits_remoteip_when_absent() -> None:
    body_text = ""

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal body_text
        body_text = request.content.decode("utf-8")
        return httpx.Response(200, json={"success": True})

    verifier = TurnstileVerifier(
        mode="optional",
        secret_key=TEST_SECRET,
        transport=_mock_transport(handler),
    )
    assert await verifier.verify(token=TEST_TOKEN, remote_ip=None) is True
    assert "remoteip=" not in body_text


@pytest.mark.parametrize(
    "response_factory",
    [
        lambda: httpx.Response(
            200, json={"success": False, "error-codes": ["invalid-input-response"]}
        ),
        lambda: httpx.Response(200, json={"success": "true"}),
        lambda: httpx.Response(200, json=["not-a-dict"]),
        lambda: httpx.Response(200, text="<html>error</html>"),
        lambda: httpx.Response(500, json={"success": True}),
        lambda: httpx.Response(302, headers={"Location": "https://evil.example/"}),
        lambda: httpx.Response(
            200, json={"success": True, "hostname": "wrong.example", "action": "demo_query"}
        ),
        lambda: httpx.Response(
            200, json={"success": True, "hostname": "demo.provena.example", "action": "other"}
        ),
    ],
)
async def test_turnstile_fails_closed_on_invalid_or_rejected_responses(
    response_factory: Any,
) -> None:
    verifier = TurnstileVerifier(
        mode="optional",
        secret_key=TEST_SECRET,
        expected_hostname="demo.provena.example",
        expected_action="demo_query",
        transport=_mock_transport(lambda _req: response_factory()),
    )
    with pytest.raises(TurnstileFailedError) as exc_info:
        await verifier.verify(token=TEST_TOKEN, remote_ip="203.0.113.42")
    assert TEST_SECRET not in exc_info.value.message
    assert TEST_TOKEN not in exc_info.value.message


@pytest.mark.parametrize(
    "exc",
    [
        httpx.ReadTimeout("timed out"),
        httpx.ConnectError("connection refused"),
        json.JSONDecodeError("bad", "", 0),
    ],
)
async def test_turnstile_fails_closed_on_network_errors(exc: Exception) -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        raise exc

    verifier = TurnstileVerifier(
        mode="optional",
        secret_key=TEST_SECRET,
        transport=_mock_transport(handler),
    )
    with pytest.raises(TurnstileFailedError) as exc_info:
        await verifier.verify(token=TEST_TOKEN, remote_ip="203.0.113.42")
    assert TEST_SECRET not in exc_info.value.message
    assert TEST_TOKEN not in exc_info.value.message
