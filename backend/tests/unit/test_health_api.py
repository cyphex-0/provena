from __future__ import annotations

import asyncio
from typing import Any

import httpx
import pytest

from provena.core.config import Settings
from provena.main import create_app
from tests.unit.test_config import _base_env


def _unreachable_db_settings(**overrides: Any) -> Settings:
    env = _base_env()
    env["DATABASE_URL"] = "postgresql+asyncpg://bad:bad@127.0.0.1:1/unreachable"
    env["DATABASE_URL_DIRECT"] = "postgresql+asyncpg://bad:bad@127.0.0.1:1/unreachable"
    env["PUBLIC_FRONTEND_ORIGIN"] = "https://provena.example.com"
    env["AUTH_TRANSPORT"] = "bearer"
    env.update(overrides)
    return Settings(**env)


@pytest.mark.unit
async def test_health_endpoint_is_strictly_db_free_and_sets_cors_and_request_id() -> None:
    settings = _unreachable_db_settings()
    app = create_app(settings=settings)

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client,
    ):
        assert isinstance(app.state.heavy_task_semaphore, asyncio.Semaphore)
        assert isinstance(app.state.argon2_semaphore, asyncio.Semaphore)
        assert app.state.heavy_task_semaphore._value == 1  # noqa: SLF001
        assert app.state.argon2_semaphore._value == 1  # noqa: SLF001

        resp = await client.get(
            "/api/v1/health",
            headers={
                "Origin": "https://provena.example.com",
                "X-Request-ID": "req-abc-123",
            },
        )

    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["job_runner_mode"] == "inprocess_db"
    assert isinstance(body["version"], str)
    assert body["version"]
    assert resp.headers["X-Request-ID"] == "req-abc-123"
    assert resp.headers["access-control-allow-origin"] == "https://provena.example.com"
    assert resp.headers["access-control-allow-origin"] != "*"
    exposed = {
        h.strip().lower() for h in resp.headers.get("access-control-expose-headers", "").split(",")
    }
    assert {"x-request-id", "retry-after", "content-disposition"}.issubset(exposed)


@pytest.mark.unit
async def test_cors_preflight_allows_required_headers_and_rejects_foreign_origin() -> None:
    settings = _unreachable_db_settings()
    app = create_app(settings=settings)

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client,
    ):
        ok_preflight = await client.options(
            "/api/v1/workspaces",
            headers={
                "Origin": "https://provena.example.com",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": (
                    "Authorization,Content-Type,X-Request-ID,X-Internal-Wakeup-Token"
                ),
            },
        )
        assert ok_preflight.status_code == 200
        assert ok_preflight.headers["access-control-allow-origin"] == "https://provena.example.com"
        allowed_hdrs = {
            h.strip().lower()
            for h in ok_preflight.headers.get("access-control-allow-headers", "").split(",")
        }
        assert {
            "authorization",
            "content-type",
            "x-request-id",
            "x-internal-wakeup-token",
        }.issubset(allowed_hdrs)

        bad_preflight = await client.options(
            "/api/v1/workspaces",
            headers={
                "Origin": "https://evil.example.com",
                "Access-Control-Request-Method": "POST",
            },
        )
        assert "access-control-allow-origin" not in bad_preflight.headers


@pytest.mark.unit
@pytest.mark.parametrize("auth_transport", ["cookie", "bearer"])
async def test_cors_range_preflight_and_exposed_headers(auth_transport: str) -> None:
    settings = _unreachable_db_settings(
        AUTH_TRANSPORT=auth_transport,
        COOKIE_SECURE=(auth_transport == "cookie"),
    )
    app = create_app(settings=settings)

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client,
    ):
        range_preflight = await client.options(
            "/api/v1/documents/00000000-0000-0000-0000-000000000001/original",
            headers={
                "Origin": "https://provena.example.com",
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": "Range",
            },
        )
        assert range_preflight.status_code == 200
        assert range_preflight.headers["access-control-allow-origin"] == (
            "https://provena.example.com"
        )
        if auth_transport == "cookie":
            assert range_preflight.headers.get("access-control-allow-credentials") == "true"
        else:
            assert range_preflight.headers.get("access-control-allow-credentials") != "true"
        allowed_hdrs = {
            h.strip().lower()
            for h in range_preflight.headers.get("access-control-allow-headers", "").split(",")
        }
        assert "range" in allowed_hdrs

        get_resp = await client.get(
            "/api/v1/health",
            headers={"Origin": "https://provena.example.com"},
        )
        exposed = {
            h.strip().lower()
            for h in get_resp.headers.get("access-control-expose-headers", "").split(",")
        }
        assert {
            "x-request-id",
            "retry-after",
            "content-disposition",
            "accept-ranges",
            "content-length",
            "content-range",
        }.issubset(exposed)


@pytest.mark.unit
async def test_ready_returns_503_without_leaking_secrets_when_db_unreachable() -> None:
    settings = _unreachable_db_settings()
    app = create_app(settings=settings)

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client,
    ):
        resp = await client.get("/api/v1/ready")

    assert resp.status_code == 503
    body = resp.json()
    assert body["status"] == "degraded"
    assert body["db_ok"] is False
    assert body["pgvector_extversion"] is None
    assert "bad:bad" not in resp.text
