from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import UUID

import httpx
import pytest
from jsonschema import Draft202012Validator
from seed.seed_demo import run_seed
from sqlalchemy import text

from provena.core.errors import AllProvidersRateLimitedError, ErrorCode
from provena.db.dsn import get_db_ssl_mode_from_env
from provena.db.session import create_db_engine, create_session_factory
from provena.main import create_app
from provena.providers.adapters.base import FailoverEvent
from provena.storage.local import LocalObjectStorage
from tests.integration.conftest import resolve_test_database_url
from tests.integration.test_chat_api import (
    CountingFakeRouter,
    _create_bearer_session,
    _create_workspace,
    _make_scripted_agent_responses,
    _seed_searchable_workspace_doc,
    make_chat_test_settings,
    parse_sse_frames,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from sqlalchemy.ext.asyncio import AsyncEngine

pytestmark = pytest.mark.contract


@pytest.fixture
async def db_engine() -> AsyncIterator[AsyncEngine]:
    url = resolve_test_database_url()
    ssl_mode = get_db_ssl_mode_from_env()
    engine = create_db_engine(url, pool_mode="pgbouncer", ssl_mode=ssl_mode)
    try:
        yield engine
    finally:
        await engine.dispose()


_SCHEMA_PATH = Path(__file__).resolve().parents[3] / "contracts" / "sse-events.schema.json"


def _load_chat_validator() -> Draft202012Validator:
    schema = json.loads(_SCHEMA_PATH.read_text(encoding="utf-8"))
    sub_schema = {
        "$schema": schema["$schema"],
        "$defs": schema["$defs"],
        "$ref": "#/$defs/chat_stream_event",
    }
    return Draft202012Validator(sub_schema)


async def test_all_chat_sse_frames_conform_strictly_to_contract_schema(  # noqa: PLR0915
    tmp_path: Path,
    db_engine: AsyncEngine,
) -> None:
    validator = _load_chat_validator()
    settings = make_chat_test_settings(tmp_path, resolve_test_database_url())
    storage = LocalObjectStorage(tmp_path)
    factory = create_session_factory(db_engine)
    await run_seed(settings=settings, engine=db_engine, storage=storage)

    failover = FailoverEvent(
        from_provider="gemini",
        to_provider="openrouter",
        reason_code="rate_limited",
        message="Primary 429; switched to backup.",
    )
    router = CountingFakeRouter(
        chat_responses=_make_scripted_agent_responses(
            answer_markdown="Unsecured limit is BDT 75 lakh [[c1]].",
            citation_keys=["c1"],
        ),
        emit_failover=failover,
    )
    app = create_app(
        settings,
        engine=db_engine,
        storage=storage,
        model_router=router,  # type: ignore[arg-type]
        start_job_runner=False,
    )
    seen_event_types: set[str] = set()
    try:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://test",
            ) as client,
        ):
            headers, _ = await _create_bearer_session(client)
            demo = (await client.get("/api/v1/demo")).json()

            # 1. All 3 seeded Demo starter prompts (table+low_ocr, conflict_summary, abstained).
            demo_conv = (
                await client.post(
                    f"/api/v1/workspaces/{demo['workspace_id']}/conversations",
                    json={},
                    headers=headers,
                )
            ).json()
            assert len(demo["starter_prompts"]) >= 3
            for starter in demo["starter_prompts"]:
                resp = await client.post(
                    f"/api/v1/conversations/{demo_conv['id']}/query",
                    json={"prompt": starter["prompt"], "starter_prompt_id": starter["id"]},
                    headers=headers,
                )
                assert resp.status_code == 200
                assert resp.headers["cache-control"] == "no-cache"
                assert resp.headers["x-accel-buffering"] == "no"
                frames = parse_sse_frames(resp.text)
                assert frames[0]["event"] == "meta"
                assert frames[-1]["event"] == "done"
                for frame in frames:
                    validator.validate(frame)
                    seen_event_types.add(frame["event"])

            # 2. Live ProvenaAgenticPipeline run with failover_toast.
            ws_id = await _create_workspace(client, headers, "Contract Live WS")
            await _seed_searchable_workspace_doc(
                factory, settings=settings, workspace_id=UUID(ws_id)
            )
            live_conv = (
                await client.post(
                    f"/api/v1/workspaces/{ws_id}/conversations", json={}, headers=headers
                )
            ).json()
            live_resp = await client.post(
                f"/api/v1/conversations/{live_conv['id']}/query",
                json={"prompt": "What is the BRPD-14 unsecured loan ceiling?"},
                headers=headers,
            )
            assert live_resp.status_code == 200
            assert live_resp.headers["cache-control"] == "no-cache"
            assert live_resp.headers["x-accel-buffering"] == "no"
            live_frames = parse_sse_frames(live_resp.text)
            assert live_frames[0]["event"] == "meta"
            assert live_frames[-1]["event"] == "done"
            for frame in live_frames:
                validator.validate(frame)
                seen_event_types.add(frame["event"])

            # 3. Mid-stream error stream (ALL_PROVIDERS_RATE_LIMITED).
            app.state.model_router = CountingFakeRouter(
                raise_on_chat=AllProvidersRateLimitedError(retry_after_seconds=25)
            )
            err_resp = await client.post(
                f"/api/v1/conversations/{live_conv['id']}/query",
                json={"prompt": "Trigger mid-stream error?"},
                headers=headers,
            )
            assert err_resp.status_code == 200
            assert err_resp.headers["cache-control"] == "no-cache"
            assert err_resp.headers["x-accel-buffering"] == "no"
            err_frames = parse_sse_frames(err_resp.text)
            assert err_frames[-1]["event"] == "error"
            assert err_frames[-1]["data"]["code"] == ErrorCode.ALL_PROVIDERS_RATE_LIMITED.value
            for frame in err_frames:
                validator.validate(frame)
                seen_event_types.add(frame["event"])

        # Every single one of the 8 contract Chat SSE events validated.
        assert seen_event_types == {
            "meta",
            "status",
            "trace_step",
            "token",
            "citation",
            "failover_toast",
            "done",
            "error",
        }
    finally:
        async with factory() as session, session.begin():
            await session.execute(
                text(
                    "TRUNCATE TABLE workspaces, users, quota_usage_daily, "
                    "demo_rate_limit_buckets, demo_response_cache, embedding_profiles CASCADE"
                )
            )
