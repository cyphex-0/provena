from __future__ import annotations

from unittest.mock import AsyncMock, patch

import httpx
import pytest

from provena.core.config import Settings
from provena.jobs.repository import SweepResult
from provena.main import create_app
from tests.unit.test_config import _base_env

pytestmark = pytest.mark.unit


def _settings_with_wakeup(token: str | None) -> Settings:
    env = _base_env()
    env["DATABASE_URL"] = "postgresql+asyncpg://bad:bad@127.0.0.1:1/unreachable"
    env["DATABASE_URL_DIRECT"] = "postgresql+asyncpg://bad:bad@127.0.0.1:1/unreachable"
    if token is None:
        env.pop("INTERNAL_WAKEUP_TOKEN", None)
    else:
        env["INTERNAL_WAKEUP_TOKEN"] = token
    return Settings(**env)


async def test_internal_wakeup_fails_closed_503_when_token_unset() -> None:
    app = create_app(settings=_settings_with_wakeup(None), start_job_runner=False)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client,
    ):
        resp = await client.post("/api/v1/internal/wakeup")

    assert resp.status_code == 503
    assert resp.json()["code"] == "INTERNAL_ERROR"


async def test_internal_wakeup_rejects_missing_or_wrong_token_403() -> None:
    app = create_app(settings=_settings_with_wakeup("super-secret-token"), start_job_runner=False)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client,
    ):
        missing = await client.post("/api/v1/internal/wakeup")
        wrong = await client.post(
            "/api/v1/internal/wakeup",
            headers={"X-Internal-Wakeup-Token": "wrong-token"},
        )

    assert missing.status_code == 403
    assert missing.json()["code"] == "FORBIDDEN"
    assert wrong.status_code == 403
    assert wrong.json()["code"] == "FORBIDDEN"
    assert not app.state.job_wakeup_event.is_set()


async def test_internal_wakeup_sweeps_expired_leases_and_sets_event_when_valid() -> None:
    app = create_app(settings=_settings_with_wakeup("super-secret-token"), start_job_runner=False)
    mock_sweep = AsyncMock(
        return_value=SweepResult(requeued_count=3, failed_count=1, total_swept=4)
    )
    with patch("provena.api.v1.health.sweep_expired_leases", mock_sweep):
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://testserver",
            ) as client,
        ):
            assert not app.state.job_wakeup_event.is_set()
            resp = await client.post(
                "/api/v1/internal/wakeup",
                headers={"X-Internal-Wakeup-Token": "super-secret-token"},
            )

    assert resp.status_code == 200
    assert resp.json() == {"swept_stale_leases": 4, "woke_runner": True}
    assert mock_sweep.await_count == 1
    assert app.state.job_wakeup_event.is_set()
