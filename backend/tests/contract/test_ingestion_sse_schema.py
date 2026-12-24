from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

import httpx
import pytest
from jsonschema import Draft202012Validator
from sqlalchemy import text

from provena.db.dsn import get_db_ssl_mode_from_env
from provena.db.models.document import Document, DocumentPage
from provena.db.session import create_db_engine, create_session_factory
from provena.main import create_app
from provena.storage.local import LocalObjectStorage
from tests.integration.conftest import resolve_test_database_url
from tests.integration.test_documents_api import _create_session_and_workspace, _make_settings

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


def _parse_sse_frames(raw_text: str) -> list[dict[str, Any]]:
    frames: list[dict[str, Any]] = []
    event_name: str | None = None
    data_lines: list[str] = []
    for line in raw_text.replace("\r\n", "\n").split("\n"):
        if not line:
            if event_name is not None and data_lines:
                frames.append({"event": event_name, "data": json.loads("\n".join(data_lines))})
            event_name = None
            data_lines = []
            continue
        if line.startswith("event:"):
            event_name = line[6:].strip()
        elif line.startswith("data:"):
            data_lines.append(line[5:].strip())
    if event_name is not None and data_lines:
        frames.append({"event": event_name, "data": json.loads("\n".join(data_lines))})
    return frames


def _load_ingestion_validator() -> Draft202012Validator:
    schema = json.loads(_SCHEMA_PATH.read_text(encoding="utf-8"))
    sub_schema = {
        "$schema": schema["$schema"],
        "$defs": schema["$defs"],
        "$ref": "#/$defs/ingestion_stream_event",
    }
    return Draft202012Validator(sub_schema)


async def test_ingestion_sse_events_conform_strictly_to_contract_schema(
    tmp_path: Path,
    db_engine: AsyncEngine,
) -> None:
    validator = _load_ingestion_validator()
    db_url = resolve_test_database_url()
    settings = _make_settings(tmp_path, db_url)
    app = create_app(
        settings,
        engine=db_engine,
        storage=LocalObjectStorage(tmp_path),
        start_job_runner=False,
    )
    factory = create_session_factory(db_engine)

    try:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://test",
            ) as client,
        ):
            headers, ws_id = await _create_session_and_workspace(client)
            doc_id = uuid4()
            async with factory() as session, session.begin():
                session.add(
                    Document(
                        id=doc_id,
                        workspace_id=UUID(ws_id),
                        filename="contract_test.pdf",
                        sanitized_filename="contract_test.pdf",
                        content_sha256="a" * 64,
                        mime_type="application/pdf",
                        doc_type="digital",
                        size_bytes=1234,
                        page_count=1,
                        status="ready",
                        tags=[],
                        date_source="auto",
                        original_storage_key=f"workspaces/{ws_id}/documents/{doc_id}/contract.pdf",
                    )
                )
                session.add(
                    DocumentPage(
                        id=uuid4(),
                        workspace_id=UUID(ws_id),
                        document_id=doc_id,
                        page_number=1,
                        extraction_mode=None,  # Verify pre-triage nullable extraction_mode allowed.
                        triage_reason=None,
                        status="queued",
                        markdown_content="",
                        low_ocr_confidence=False,
                        has_tables=False,
                        has_charts=False,
                    )
                )

            resp = await client.get(
                f"/api/v1/workspaces/{ws_id}/documents/events",
                headers=headers,
            )

        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("text/event-stream")
        assert resp.headers["cache-control"] == "no-cache"
        assert resp.headers["x-accel-buffering"] == "no"

        frames = _parse_sse_frames(resp.text)
        assert len(frames) >= 2
        event_names = {f["event"] for f in frames}
        assert "doc_status" in event_names
        assert "page_progress" in event_names
        assert "heartbeat" in event_names
        for frame in frames:
            validator.validate(frame)
    finally:
        async with factory() as session, session.begin():
            await session.execute(text("TRUNCATE TABLE workspaces, users CASCADE"))
