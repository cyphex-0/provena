from __future__ import annotations

import asyncio
import base64
import json
import secrets
from datetime import date
from decimal import Decimal
from typing import TYPE_CHECKING, Any
from unittest.mock import patch
from uuid import UUID, uuid4

import httpx
import pytest
from seed.seed_demo import run_seed
from sqlalchemy import func, select, text
from starlette.requests import Request as StarletteRequest

from provena.auth.dependencies import SESSION_COOKIE_NAME
from provena.auth.turnstile import TurnstileVerifier
from provena.core.config import Settings
from provena.core.errors import AllProvidersRateLimitedError, ErrorCode
from provena.core.logging import registered_secret
from provena.core.normalization import normalize_for_search
from provena.db.models.chat import Conversation, Message, MessageCitation, TraceStep
from provena.db.models.document import Document, DocumentChunk
from provena.db.models.ops import QuotaUsageDaily
from provena.db.models.workspace import EmbeddingProfile, Workspace
from provena.db.session import create_session_factory, serialize_halfvec_literal
from provena.demo.guard import (
    DEMO_GLOBAL_BUCKET_KEY,
    DEMO_GLOBAL_BUCKET_TYPE,
    DemoConcurrencyLimiter,
)
from provena.main import create_app
from provena.providers.adapters.base import (
    ChatRequest,
    ChatResponse,
    EmbeddingRequest,
    EmbeddingResponse,
    FailoverEvent,
    RerankResponse,
    TokenUsage,
)
from provena.providers.catalog import load_catalog_service
from provena.retrieval.contracts import (
    PipelineContext,
    PipelineEvent,
    PipelineEventEmitter,
    PipelineResult,
    RetrievalQAPipeline,
    TraceCollector,
)
from provena.storage.local import LocalObjectStorage
from tests.integration.conftest import resolve_test_database_url

if TYPE_CHECKING:
    from pathlib import Path

    from sqlalchemy.ext.asyncio import AsyncEngine

pytestmark = pytest.mark.integration


def make_chat_test_settings(
    tmp_path: Path,
    db_url: str,
    **overrides: Any,
) -> Settings:
    kek = base64.b64encode(secrets.token_bytes(32)).decode("ascii")
    env: dict[str, Any] = {
        "APP_ENV": "test",
        "PUBLIC_FRONTEND_ORIGIN": "http://localhost:3000",
        "PUBLIC_BACKEND_ORIGIN": "http://localhost:8000",
        "DATABASE_URL": db_url,
        "DATABASE_URL_DIRECT": db_url,
        "DB_POOL_MODE": "pgbouncer",
        "DB_SSL_MODE": "disable",
        "STORAGE_BACKEND": "local",
        "LOCAL_STORAGE_PATH": str(tmp_path / "storage"),
        "UPLOAD_STRATEGY": "direct_backend",
        "AUTH_TRANSPORT": "bearer",
        "COOKIE_SECURE": "false",
        "BYOK_KEK_KEYS": json.dumps({"v1": kek}),
        "BYOK_ACTIVE_KEK_VERSION": "v1",
        "BYOK_FINGERPRINT_KEY": secrets.token_hex(32),
        "ASSET_URL_SIGNING_KEY": secrets.token_hex(32),
        "DEMO_MAX_CONCURRENT_PER_SESSION": 1,
        "DEMO_MAX_CONCURRENT_GLOBAL": 2,
        "DEMO_GLOBAL_DAILY_QUERIES": 100,
        "DEMO_GLOBAL_DAILY_TOKENS": 100000,
        "DEMO_RATE_LIMIT_SESSION_PER_HOUR": 50,
        "DEMO_RATE_LIMIT_IP_PER_HOUR": 100,
        "TURNSTILE_MODE": "off",
        "ARGON2_MEMORY_COST_KIB": 8192,
        "ARGON2_TIME_COST": 1,
        "ARGON2_PARALLELISM": 1,
    }
    env.update(overrides)
    return Settings(**env)


def parse_sse_frames(raw_text: str) -> list[dict[str, Any]]:
    """Parse standard SSE stream ignoring comment keepalive lines starting with ':'."""
    frames: list[dict[str, Any]] = []
    event_name: str | None = None
    data_lines: list[str] = []
    for line in raw_text.replace("\r\n", "\n").split("\n"):
        if line.startswith(":"):
            continue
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


def _basis_vec(dim: int, slot: int) -> list[float]:
    vec = [0.0] * dim
    vec[slot % dim] = 1.0
    return vec


class CountingFakeRouter:
    """Deterministic ModelRouter double tracking every AI call and optional failover/block."""

    def __init__(  # noqa: PLR0913
        self,
        *,
        dim: int = 1024,
        chat_responses: list[ChatResponse] | None = None,
        emit_failover: FailoverEvent | None = None,
        raise_on_chat: BaseException | None = None,
        block_event: asyncio.Event | None = None,
        started_event: asyncio.Event | None = None,
        cancelled_event: asyncio.Event | None = None,
    ) -> None:
        self._dim = dim
        self._chat_responses = list(chat_responses or [])
        self._emit_failover = emit_failover
        self._raise_on_chat = raise_on_chat
        self._block_event = block_event
        self._started_event = started_event
        self._cancelled_event = cancelled_event
        self.embed_calls = 0
        self.chat_calls = 0
        self.rerank_calls = 0

    @property
    def total_calls(self) -> int:
        return self.embed_calls + self.chat_calls + self.rerank_calls

    async def embed(self, request: EmbeddingRequest, **kwargs: Any) -> EmbeddingResponse:  # noqa: ARG002
        self.embed_calls += 1
        vec = _basis_vec(self._dim, 0)
        return EmbeddingResponse(
            vectors=[list(vec) for _ in request.texts],
            dimensions=self._dim,
            provider_id="mock-embed-provider",
            model_id="mock-embed-model",
            space_key=request.profile.space_key,
            usage=TokenUsage(input_tokens=8, output_tokens=0),
        )

    async def rerank(self, *args: Any, **kwargs: Any) -> RerankResponse:  # noqa: ARG002
        self.rerank_calls += 1
        return RerankResponse(results=[], provider_id=None, model_id=None, unavailable=True)

    async def chat(  # noqa: C901
        self,
        request: ChatRequest,  # noqa: ARG002
        *,
        role: str = "final_synthesizer",
        on_failover: Any = None,
        **kwargs: Any,  # noqa: ARG002
    ) -> ChatResponse:
        self.chat_calls += 1
        if self._emit_failover is not None and role == "final_synthesizer":
            event = self._emit_failover
            self._emit_failover = None
            if on_failover is not None:
                res = on_failover(event)
                if asyncio.iscoroutine(res):
                    await res
        if self._started_event is not None:
            self._started_event.set()
        if self._block_event is not None:
            try:
                await self._block_event.wait()
            except asyncio.CancelledError:
                if self._cancelled_event is not None:
                    self._cancelled_event.set()
                raise
        if self._raise_on_chat is not None:
            raise self._raise_on_chat
        if self._chat_responses and role == "final_synthesizer":
            return self._chat_responses[-1]
        if self._chat_responses and role == "fast_router":
            return (
                self._chat_responses.pop(0)
                if len(self._chat_responses) > 1
                else ChatResponse(
                    text=json.dumps(
                        {
                            "query_class": "single_fact",
                            "resolved_query": "What is the loan ceiling?",
                            "followup_resolved": False,
                            "decomposed": False,
                            "sub_queries": ["What is the loan ceiling?"],
                            "verdict": "supported",
                            "unsupported_sub_questions": [],
                            "rationale": "Supported by retrieved evidence.",
                            "conflict_status": "none",
                            "summary": "No conflicts detected.",
                        }
                    ),
                    provider_id="mock-fast",
                    model_id="mock-fast-m",
                    usage=TokenUsage(input_tokens=20, output_tokens=15),
                    estimated_cost_usd=Decimal("0.000000"),
                )
            )
        # Safe default structured responses for agent roles.
        if role == "fast_router":
            payload = {
                "query_class": "single_fact",
                "resolved_query": "What is the loan ceiling?",
                "followup_resolved": False,
                "decomposed": False,
                "sub_queries": ["What is the loan ceiling?"],
                "verdict": "supported",
                "unsupported_sub_questions": [],
                "rationale": "Supported by retrieved evidence.",
                "conflict_status": "none",
                "summary": "No conflicts detected.",
            }
            return ChatResponse(
                text=json.dumps(payload),
                provider_id="mock-fast",
                model_id="mock-fast-m",
                usage=TokenUsage(input_tokens=20, output_tokens=15),
                estimated_cost_usd=Decimal("0.000000"),
            )
        synth_payload = {
            "content_markdown": "The maximum unsecured loan ceiling is BDT 75 lakh [[c1]].",
            "abstained": False,
            "inferred": False,
            "citations": [{"citation_key": "c1"}],
        }
        return ChatResponse(
            text=json.dumps(synth_payload),
            provider_id="mock-synth",
            model_id="mock-synth-m",
            usage=TokenUsage(input_tokens=50, output_tokens=30),
            estimated_cost_usd=Decimal("0.000000"),
        )


def _make_scripted_agent_responses(
    *,
    answer_markdown: str,
    citation_keys: list[str] | None = None,
    secret_note: str | None = None,
) -> list[ChatResponse]:
    note_suffix = f" key={secret_note}" if secret_note else ""
    cls_resp = ChatResponse(
        text=json.dumps(
            {
                "query_class": "single_fact",
                "resolved_query": "What is the loan ceiling?",
                "followup_resolved": False,
                "rationale": f"Direct lookup{note_suffix}",
            },
            ensure_ascii=False,
        ),
        provider_id="mock-fast",
        model_id="mock-fast-m",
        usage=TokenUsage(input_tokens=10, output_tokens=8),
        estimated_cost_usd=Decimal("0.000000"),
    )
    grade_resp = ChatResponse(
        text=json.dumps(
            {
                "verdict": "supported",
                "unsupported_sub_questions": [],
                "rationale": f"Chunk directly answers{note_suffix}",
            },
            ensure_ascii=False,
        ),
        provider_id="mock-fast",
        model_id="mock-fast-m",
        usage=TokenUsage(input_tokens=12, output_tokens=8),
        estimated_cost_usd=Decimal("0.000000"),
    )
    synth_resp = ChatResponse(
        text=json.dumps(
            {
                "content_markdown": answer_markdown,
                "abstained": False,
                "inferred": False,
                # verify_citations verifies inline [[cN]] markers directly against candidate pool.
                "citations": [],
            },
            ensure_ascii=False,
        ),
        provider_id="mock-synth",
        model_id="mock-synth-m",
        usage=TokenUsage(input_tokens=40, output_tokens=25),
        estimated_cost_usd=Decimal("0.000000"),
    )
    _ = citation_keys
    return [cls_resp, grade_resp, synth_resp]


async def _create_bearer_session(client: httpx.AsyncClient) -> tuple[dict[str, str], str]:
    resp = await client.post("/api/v1/auth/session")
    assert resp.status_code == 200
    data = resp.json()
    return {"Authorization": f"Bearer {data['session_token']}"}, str(data["session_id"])


async def _create_workspace(client: httpx.AsyncClient, headers: dict[str, str], name: str) -> str:
    resp = await client.post("/api/v1/workspaces", json={"name": name}, headers=headers)
    assert resp.status_code == 201
    return str(resp.json()["id"])


async def _seed_searchable_workspace_doc(  # noqa: PLR0913
    factory: Any,
    *,
    settings: Settings,
    workspace_id: UUID,
    filename: str = "BRPD_Test_2025.pdf",
    content: str = "Maximum unsecured loan ceiling is BDT 75 lakh under BRPD-14.",
    status: str = "ready",
) -> tuple[UUID, UUID, int]:
    catalog = load_catalog_service(settings)
    cat_profile = next(p for p in catalog.provider_catalog.embedding_profiles if p.enabled)
    dim = cat_profile.indexed_dims
    doc_id = uuid4()
    chunk_id = uuid4()
    async with factory() as session, session.begin():
        profile = await session.scalar(
            select(EmbeddingProfile)
            .where(EmbeddingProfile.space_key == cat_profile.space_key)
            .limit(1)
        )
        if profile is None:
            profile = EmbeddingProfile(
                id=uuid4(),
                provider_id=cat_profile.provider_id,
                model_id=cat_profile.model_id,
                dimensions=dim,
                normalization_mode=cat_profile.normalization_mode,
                space_key=cat_profile.space_key,
                is_active_default=True,
            )
            session.add(profile)
            await session.flush()

        ws = await session.get(Workspace, workspace_id)
        assert ws is not None
        ws.embedding_profile_id = profile.id
        ws.reindex_required = False

        session.add(
            Document(
                id=doc_id,
                workspace_id=workspace_id,
                filename=filename,
                sanitized_filename=filename,
                content_sha256=secrets.token_hex(32),
                mime_type="application/pdf",
                doc_type="digital",
                size_bytes=512,
                page_count=1,
                status=status,
                tags=["circular"],
                document_date=date(2025, 2, 1),
                document_year=2025,
                date_source="user",
                original_storage_key=f"workspaces/{workspace_id}/documents/{doc_id}/{filename}",
            )
        )
        await session.flush()
        session.add(
            DocumentChunk(
                id=chunk_id,
                workspace_id=workspace_id,
                document_id=doc_id,
                chunk_index=0,
                content=content,
                normalized_text=normalize_for_search(content),
                token_count=16,
                primary_page=1,
                page_numbers=[1],
                section_heading="Section 1",
                document_year=2025,
                tags=["circular"],
                low_ocr_confidence=False,
            )
        )
        await session.flush()
        vec_lit = serialize_halfvec_literal(_basis_vec(dim, 0), dim)
        await session.execute(
            text(
                "INSERT INTO chunk_embeddings "  # noqa: S608 — validated int dim cast
                "(chunk_id, embedding_profile_id, workspace_id, embedding_dim, embedding) "
                f"VALUES (:cid, :pid, :wid, :dim, CAST(:vec AS halfvec({int(dim)})))"
            ),
            {
                "cid": chunk_id,
                "pid": profile.id,
                "wid": workspace_id,
                "dim": dim,
                "vec": vec_lit,
            },
        )
    return doc_id, chunk_id, dim


async def _truncate_all(factory: Any) -> None:
    async with factory() as session, session.begin():
        await session.execute(
            text(
                "TRUNCATE TABLE workspaces, users, quota_usage_daily, "
                "demo_rate_limit_buckets, demo_response_cache, embedding_profiles CASCADE"
            )
        )


async def test_conversation_crud_auto_title_and_cascade_delete(
    tmp_path: Path,
    db_engine: AsyncEngine,
) -> None:
    settings = make_chat_test_settings(tmp_path, resolve_test_database_url())
    router = CountingFakeRouter(
        chat_responses=_make_scripted_agent_responses(
            answer_markdown="BDT 75 lakh [[c1]].",
            citation_keys=["c1"],
        )
    )
    app = create_app(
        settings,
        engine=db_engine,
        storage=LocalObjectStorage(tmp_path),
        model_router=router,  # type: ignore[arg-type]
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
            headers, _ = await _create_bearer_session(client)
            ws_id = await _create_workspace(client, headers, "CRUD WS")
            await _seed_searchable_workspace_doc(
                factory, settings=settings, workspace_id=UUID(ws_id)
            )

            # Create two conversations to verify updated_at ordering.
            c1 = (
                await client.post(
                    f"/api/v1/workspaces/{ws_id}/conversations", json={}, headers=headers
                )
            ).json()
            assert c1["title_source"] == "auto"
            c2 = (
                await client.post(
                    f"/api/v1/workspaces/{ws_id}/conversations",
                    json={"title": "Custom Named Thread"},
                    headers=headers,
                )
            ).json()
            assert c2["title_source"] == "user"

            # Query c1 -> auto-titles from first prompt & bubbles c1 to top of list.
            q_resp = await client.post(
                f"/api/v1/conversations/{c1['id']}/query",
                json={"prompt": "What is the BRPD-14 unsecured loan ceiling?"},
                headers=headers,
            )
            assert q_resp.status_code == 200
            frames = parse_sse_frames(q_resp.text)
            assert frames[0]["event"] == "meta"
            assert frames[0]["data"]["auto_title"] == "What is the BRPD-14 unsecured loan ceiling?"
            assert frames[-1]["event"] == "done", frames[-1]
            assistant_msg_id = frames[0]["data"]["message_id"]

            listed = (
                await client.get(f"/api/v1/workspaces/{ws_id}/conversations", headers=headers)
            ).json()
            assert listed["total"] == 2
            assert listed["items"][0]["id"] == c1["id"]
            assert listed["items"][0]["title"] == "What is the BRPD-14 unsecured loan ceiling?"
            assert listed["items"][0]["title_source"] == "auto"

            # Inline rename sets title_source='user' and preserves title across queries.
            patched = (
                await client.patch(
                    f"/api/v1/conversations/{c1['id']}",
                    json={"title": "Renamed Loan Thread"},
                    headers=headers,
                )
            ).json()
            assert patched["title"] == "Renamed Loan Thread"
            assert patched["title_source"] == "user"

            # Messages endpoint returns full thread with citations & trace metadata.
            msgs = (
                await client.get(f"/api/v1/conversations/{c1['id']}/messages", headers=headers)
            ).json()
            assert msgs["total"] == 2
            assert msgs["items"][0]["role"] == "user"
            assert msgs["items"][1]["id"] == assistant_msg_id
            assert msgs["items"][1]["status"] == "complete"
            assert len(msgs["items"][1]["citations"]) == 1
            assert msgs["items"][1]["trace_step_count"] >= 1

            # Delete hard-cascades messages, citations, and trace steps.
            del_resp = await client.delete(f"/api/v1/conversations/{c1['id']}", headers=headers)
            assert del_resp.status_code == 200
            assert del_resp.json() == {"deleted": True, "conversation_id": c1["id"]}

            async with factory() as session:
                assert await session.get(Conversation, UUID(c1["id"])) is None
                assert (
                    await session.scalar(
                        select(func.count(Message.id)).where(
                            Message.conversation_id == UUID(c1["id"])
                        )
                    )
                    == 0
                )
                assert (
                    await session.scalar(
                        select(func.count(MessageCitation.id)).where(
                            MessageCitation.message_id == UUID(assistant_msg_id)
                        )
                    )
                    == 0
                )
                assert (
                    await session.scalar(
                        select(func.count(TraceStep.id)).where(
                            TraceStep.message_id == UUID(assistant_msg_id)
                        )
                    )
                    == 0
                )
    finally:
        await _truncate_all(factory)


async def test_demo_two_anonymous_sessions_are_strictly_isolated(
    tmp_path: Path,
    db_engine: AsyncEngine,
) -> None:
    settings = make_chat_test_settings(tmp_path, resolve_test_database_url())
    storage = LocalObjectStorage(tmp_path)
    factory = create_session_factory(db_engine)
    await run_seed(settings=settings, engine=db_engine, storage=storage)
    router = CountingFakeRouter()

    app = create_app(
        settings,
        engine=db_engine,
        storage=storage,
        model_router=router,  # type: ignore[arg-type]
        start_job_runner=False,
    )
    try:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://test",
            ) as client,
        ):
            demo = (await client.get("/api/v1/demo")).json()
            demo_ws_id = demo["workspace_id"]
            starter = demo["starter_prompts"][0]

            headers_a, _ = await _create_bearer_session(client)
            headers_b, _ = await _create_bearer_session(client)

            conv_a = (
                await client.post(
                    f"/api/v1/workspaces/{demo_ws_id}/conversations", json={}, headers=headers_a
                )
            ).json()
            q_a = await client.post(
                f"/api/v1/conversations/{conv_a['id']}/query",
                json={"prompt": starter["prompt"], "starter_prompt_id": starter["id"]},
                headers=headers_a,
            )
            assert q_a.status_code == 200
            msg_a_id = parse_sse_frames(q_a.text)[0]["data"]["message_id"]

            # Session B sees ZERO of Session A's conversations and gets 404 on every route.
            list_b = (
                await client.get(
                    f"/api/v1/workspaces/{demo_ws_id}/conversations", headers=headers_b
                )
            ).json()
            assert list_b["total"] == 0
            assert list_b["items"] == []

            for call in (
                client.get(f"/api/v1/conversations/{conv_a['id']}/messages", headers=headers_b),
                client.patch(
                    f"/api/v1/conversations/{conv_a['id']}",
                    json={"title": "Hijack"},
                    headers=headers_b,
                ),
                client.delete(f"/api/v1/conversations/{conv_a['id']}", headers=headers_b),
                client.post(
                    f"/api/v1/conversations/{conv_a['id']}/query",
                    json={"prompt": "Hijack query?"},
                    headers=headers_b,
                ),
                client.get(f"/api/v1/messages/{msg_a_id}/trace", headers=headers_b),
                client.post(f"/api/v1/messages/{msg_a_id}/stop", headers=headers_b),
            ):
                resp = await call
                assert resp.status_code == 404
    finally:
        await _truncate_all(factory)


async def test_workspace_empty_and_reindex_required_make_zero_ai_calls(
    tmp_path: Path,
    db_engine: AsyncEngine,
) -> None:
    settings = make_chat_test_settings(tmp_path, resolve_test_database_url())
    router = CountingFakeRouter()
    app = create_app(
        settings,
        engine=db_engine,
        storage=LocalObjectStorage(tmp_path),
        model_router=router,  # type: ignore[arg-type]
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
            headers, _ = await _create_bearer_session(client)
            ws_id = await _create_workspace(client, headers, "Empty WS")
            conv = (
                await client.post(
                    f"/api/v1/workspaces/{ws_id}/conversations", json={}, headers=headers
                )
            ).json()

            # 0 docs -> 409 WORKSPACE_EMPTY.
            empty_resp = await client.post(
                f"/api/v1/conversations/{conv['id']}/query",
                json={"prompt": "What does the policy say?"},
                headers=headers,
            )
            assert empty_resp.status_code == 409
            assert empty_resp.json()["code"] == ErrorCode.WORKSPACE_EMPTY.value
            assert router.total_calls == 0

            # Only queued/failed doc -> still 409 WORKSPACE_EMPTY.
            await _seed_searchable_workspace_doc(
                factory, settings=settings, workspace_id=UUID(ws_id), status="failed"
            )
            failed_only = await client.post(
                f"/api/v1/conversations/{conv['id']}/query",
                json={"prompt": "What does the policy say?"},
                headers=headers,
            )
            assert failed_only.status_code == 409
            assert failed_only.json()["code"] == ErrorCode.WORKSPACE_EMPTY.value
            assert router.total_calls == 0

            # Add ready doc, mark reindex_required=True -> 409 REINDEX_REQUIRED.
            await _seed_searchable_workspace_doc(
                factory, settings=settings, workspace_id=UUID(ws_id), status="ready"
            )
            async with factory() as session, session.begin():
                ws = await session.get(Workspace, UUID(ws_id))
                assert ws is not None
                ws.reindex_required = True

            reindex_resp = await client.post(
                f"/api/v1/conversations/{conv['id']}/query",
                json={"prompt": "What does the policy say?"},
                headers=headers,
            )
            assert reindex_resp.status_code == 409
            assert reindex_resp.json()["code"] == ErrorCode.REINDEX_REQUIRED.value
            assert router.total_calls == 0

            # Zero messages persisted across all rejected pre-stream calls.
            async with factory() as session:
                msg_count = await session.scalar(
                    select(func.count(Message.id)).where(
                        Message.conversation_id == UUID(conv["id"])
                    )
                )
            assert msg_count == 0
    finally:
        await _truncate_all(factory)


async def test_prompt_validation_accepts_bengali_and_rejects_gibberish(
    tmp_path: Path,
    db_engine: AsyncEngine,
) -> None:
    settings = make_chat_test_settings(tmp_path, resolve_test_database_url())
    router = CountingFakeRouter(
        chat_responses=_make_scripted_agent_responses(
            answer_markdown="সর্বোচ্চ ঋণসীমা ৭৫ লক্ষ টাকা [[c1]]।",
            citation_keys=["c1"],
        )
    )
    app = create_app(
        settings,
        engine=db_engine,
        storage=LocalObjectStorage(tmp_path),
        model_router=router,  # type: ignore[arg-type]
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
            headers, _ = await _create_bearer_session(client)
            ws_id = await _create_workspace(client, headers, "Bengali WS")
            await _seed_searchable_workspace_doc(
                factory, settings=settings, workspace_id=UUID(ws_id)
            )
            conv = (
                await client.post(
                    f"/api/v1/workspaces/{ws_id}/conversations", json={}, headers=headers
                )
            ).json()

            for bad_prompt in ("", "   \n\t ", "...", "??!!"):
                resp = await client.post(
                    f"/api/v1/conversations/{conv['id']}/query",
                    json={"prompt": bad_prompt},
                    headers=headers,
                )
                assert resp.status_code == 422
                assert resp.json()["code"] == ErrorCode.VALIDATION_ERROR.value
            assert router.total_calls == 0

            # Pure Bengali prompt succeeds cleanly with streaming headers.
            bn_resp = await client.post(
                f"/api/v1/conversations/{conv['id']}/query",
                json={"prompt": "জামানতবিহীন সর্বোচ্চ ঋণসীমা কত?"},
                headers=headers,
            )
            assert bn_resp.status_code == 200
            assert bn_resp.headers["cache-control"] == "no-cache"
            assert bn_resp.headers["x-accel-buffering"] == "no"
            assert bn_resp.headers["content-type"].startswith("text/event-stream")
            frames = parse_sse_frames(bn_resp.text)
            assert frames[0]["event"] == "meta"
            assert frames[-1]["event"] == "done", frames[-1]
            assert "৭৫ লক্ষ" in "".join(f["data"]["delta"] for f in frames if f["event"] == "token")
    finally:
        await _truncate_all(factory)


async def test_cached_starter_prompt_streams_with_zero_router_calls(
    tmp_path: Path,
    db_engine: AsyncEngine,
) -> None:
    settings = make_chat_test_settings(
        tmp_path,
        resolve_test_database_url(),
        # Small limit (< starter prompt length) proves Layer 2 cache bypasses DEMO_MAX_PROMPT_CHARS.
        DEMO_MAX_PROMPT_CHARS=60,
        TURNSTILE_MODE="optional",
    )
    storage = LocalObjectStorage(tmp_path)
    factory = create_session_factory(db_engine)
    await run_seed(settings=settings, engine=db_engine, storage=storage)
    router = CountingFakeRouter()

    app = create_app(
        settings,
        engine=db_engine,
        storage=storage,
        model_router=router,  # type: ignore[arg-type]
        start_job_runner=False,
    )
    try:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://test",
            ) as client,
        ):
            demo = (await client.get("/api/v1/demo")).json()
            starter = demo["starter_prompts"][1]  # multi_doc_conflict
            headers, _ = await _create_bearer_session(client)
            conv = (
                await client.post(
                    f"/api/v1/workspaces/{demo['workspace_id']}/conversations",
                    json={},
                    headers=headers,
                )
            ).json()

            resp = await client.post(
                f"/api/v1/conversations/{conv['id']}/query",
                json={"prompt": starter["prompt"], "starter_prompt_id": starter["id"]},
                headers=headers,
            )
            assert resp.status_code == 200
            assert resp.headers["cache-control"] == "no-cache"
            assert resp.headers["x-accel-buffering"] == "no"
            frames = parse_sse_frames(resp.text)
            assert router.total_calls == 0

            names = [f["event"] for f in frames]
            assert names[0] == "meta"
            assert names[-1] == "done"
            for expected in ("status", "trace_step", "citation", "token"):
                assert expected in names
            assert frames[0]["data"]["is_cached_demo"] is True
            assert frames[-1]["data"]["is_cached_demo"] is True
            assert frames[0]["data"]["message_id"] == frames[-1]["data"]["message_id"]

            # Daily quota table remains untouched for cached starter playback.
            async with factory() as session:
                quota_row = await session.scalar(
                    select(QuotaUsageDaily).where(
                        QuotaUsageDaily.bucket_type == DEMO_GLOBAL_BUCKET_TYPE,
                        QuotaUsageDaily.bucket_key == DEMO_GLOBAL_BUCKET_KEY,
                    )
                )
            assert quota_row is None
    finally:
        await _truncate_all(factory)


async def test_demo_guard_turnstile_quota_and_token_accounting(
    tmp_path: Path,
    db_engine: AsyncEngine,
) -> None:
    storage = LocalObjectStorage(tmp_path)
    factory = create_session_factory(db_engine)
    base_settings = make_chat_test_settings(
        tmp_path,
        resolve_test_database_url(),
        TURNSTILE_MODE="optional",
        DEMO_GLOBAL_DAILY_QUERIES=1,
        DEMO_GLOBAL_DAILY_TOKENS=10000,
    )
    await run_seed(settings=base_settings, engine=db_engine, storage=storage)
    router = CountingFakeRouter(
        chat_responses=_make_scripted_agent_responses(
            answer_markdown="BDT 75 lakh [[c1]].", citation_keys=["c1"]
        )
    )
    turnstile = TurnstileVerifier(
        mode="optional",
        secret_key="test-turnstile-secret",  # noqa: S106
        transport=httpx.MockTransport(lambda _req: httpx.Response(200, json={"success": True})),
    )
    app = create_app(
        base_settings,
        engine=db_engine,
        storage=storage,
        turnstile_verifier=turnstile,
        model_router=router,  # type: ignore[arg-type]
        start_job_runner=False,
    )
    try:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://test",
            ) as client,
        ):
            demo = (await client.get("/api/v1/demo")).json()
            headers, _ = await _create_bearer_session(client)
            conv = (
                await client.post(
                    f"/api/v1/workspaces/{demo['workspace_id']}/conversations",
                    json={},
                    headers=headers,
                )
            ).json()

            # Missing turnstile token on uncached custom Demo query -> 403 TURNSTILE_REQUIRED.
            no_ts = await client.post(
                f"/api/v1/conversations/{conv['id']}/query",
                json={"prompt": "Custom Demo query about BRPD-14 limit?"},
                headers=headers,
            )
            assert no_ts.status_code == 403
            assert no_ts.json()["code"] == ErrorCode.TURNSTILE_REQUIRED.value
            assert router.total_calls == 0

            # With valid token -> succeeds & atomically increments quota_usage_daily tokens.
            ok_resp = await client.post(
                f"/api/v1/conversations/{conv['id']}/query",
                json={
                    "prompt": "Custom Demo query about BRPD-14 limit?",
                    "turnstile_token": "valid-token",
                },
                headers=headers,
            )
            assert ok_resp.status_code == 200
            frames = parse_sse_frames(ok_resp.text)
            done = frames[-1]["data"]
            expected_tokens = done["input_tokens"] + done["output_tokens"]
            assert expected_tokens > 0

            async with factory() as session:
                quota_row = await session.scalar(
                    select(QuotaUsageDaily).where(
                        QuotaUsageDaily.bucket_type == DEMO_GLOBAL_BUCKET_TYPE,
                        QuotaUsageDaily.bucket_key == DEMO_GLOBAL_BUCKET_KEY,
                    )
                )
            assert quota_row is not None
            assert quota_row.query_count == 1
            assert quota_row.token_count == expected_tokens

            # Second query hits daily breaker -> 429 DEMO_QUOTA_EXHAUSTED + Retry-After header.
            exhausted = await client.post(
                f"/api/v1/conversations/{conv['id']}/query",
                json={
                    "prompt": "Another custom Demo query?",
                    "turnstile_token": "valid-token",
                },
                headers=headers,
            )
            assert exhausted.status_code == 429
            body = exhausted.json()
            assert body["code"] == ErrorCode.DEMO_QUOTA_EXHAUSTED.value
            assert body["retry_after_seconds"] > 0
            assert exhausted.headers["retry-after"] == str(body["retry_after_seconds"])
    finally:
        await _truncate_all(factory)


class _BlockingPartialPipeline(RetrievalQAPipeline):
    mode = "provena"

    def __init__(
        self,
        *,
        first_token: str,
        emitted_event: asyncio.Event,
        cancelled_event: asyncio.Event,
        **kwargs: Any,  # noqa: ARG002
    ) -> None:
        self._first_token = first_token
        self._emitted_event = emitted_event
        self._cancelled_event = cancelled_event

    async def run(
        self,
        query: str,  # noqa: ARG002
        context: PipelineContext,  # noqa: ARG002
        trace: TraceCollector,
        emit: PipelineEventEmitter | None = None,
    ) -> PipelineResult:
        step = trace.record(
            step_type="classify",
            label="Started partial test stream",
            status="ok",
            summary={"note": "streaming"},
        )
        if emit is not None:
            res1 = emit(PipelineEvent(event_type="trace_step", payload=step.to_sse_payload()))
            if asyncio.iscoroutine(res1):
                await res1
            res2 = emit(PipelineEvent(event_type="token", payload={"delta": self._first_token}))
            if asyncio.iscoroutine(res2):
                await res2
        self._emitted_event.set()
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            self._cancelled_event.set()
            raise
        msg = "Should have been cancelled"
        raise AssertionError(msg)


async def test_stop_endpoint_cancels_stream_saves_partial_and_releases_demo_slot(
    tmp_path: Path,
    db_engine: AsyncEngine,
) -> None:
    storage = LocalObjectStorage(tmp_path)
    factory = create_session_factory(db_engine)
    settings = make_chat_test_settings(
        tmp_path,
        resolve_test_database_url(),
        DEMO_MAX_CONCURRENT_PER_SESSION=1,
        DEMO_MAX_CONCURRENT_GLOBAL=1,
    )
    await run_seed(settings=settings, engine=db_engine, storage=storage)
    emitted = asyncio.Event()
    cancelled = asyncio.Event()

    app = create_app(
        settings,
        engine=db_engine,
        storage=storage,
        start_job_runner=False,
    )
    try:
        async with app.router.lifespan_context(app):
            limiter: DemoConcurrencyLimiter = app.state.demo_concurrency_limiter

            def _factory(**kwargs: Any) -> RetrievalQAPipeline:
                return _BlockingPartialPipeline(
                    first_token="Partial Bengali বাংলা ",  # noqa: S106
                    emitted_event=emitted,
                    cancelled_event=cancelled,
                    **kwargs,
                )

            with patch("provena.api.v1.chat._instantiate_pipeline", side_effect=_factory):
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app),
                    base_url="http://test",
                ) as client:
                    demo = (await client.get("/api/v1/demo")).json()
                    headers, _ = await _create_bearer_session(client)
                    conv = (
                        await client.post(
                            f"/api/v1/workspaces/{demo['workspace_id']}/conversations",
                            json={},
                            headers=headers,
                        )
                    ).json()

                    msg_id_holder: list[str] = []

                    async def _consume() -> list[dict[str, Any]]:
                        received: list[dict[str, Any]] = []
                        async with client.stream(
                            "POST",
                            f"/api/v1/conversations/{conv['id']}/query",
                            json={"prompt": "Trigger blocking stream?"},
                            headers=headers,
                        ) as resp:
                            assert resp.status_code == 200
                            buf = ""
                            async for chunk in resp.aiter_text():
                                buf += chunk
                                while "\n\n" in buf:
                                    raw_frame, buf = buf.split("\n\n", 1)
                                    parsed = parse_sse_frames(raw_frame + "\n\n")
                                    for frame in parsed:
                                        if frame["event"] == "meta":
                                            msg_id_holder.append(frame["data"]["message_id"])
                                        received.append(frame)
                        return received

                    stream_task = asyncio.create_task(_consume())
                    await asyncio.wait_for(emitted.wait(), timeout=5.0)
                    assert limiter.global_in_flight == 1
                    registry = app.state.chat_cancellation_registry
                    assert registry.active_count == 1
                    msg_id = str(next(iter(registry._handles)))  # noqa: SLF001

                    stop_resp = await client.post(
                        f"/api/v1/messages/{msg_id}/stop", headers=headers
                    )
                    assert stop_resp.status_code == 200
                    assert stop_resp.json() == {"message_id": msg_id, "status": "stopped"}

                    await asyncio.wait_for(stream_task, timeout=5.0)
                    assert cancelled.is_set()
                    assert limiter.global_in_flight == 0
                    assert msg_id_holder == [msg_id]

                    async with factory() as session:
                        row = await session.get(Message, UUID(msg_id))
                        assert row is not None
                        assert row.status == "stopped"
                        assert row.content_markdown == "Partial Bengali বাংলা "
    finally:
        await _truncate_all(factory)


async def test_client_disconnect_cancels_stream_saves_partial_and_releases_demo_slot(
    tmp_path: Path,
    db_engine: AsyncEngine,
) -> None:
    storage = LocalObjectStorage(tmp_path)
    factory = create_session_factory(db_engine)
    settings = make_chat_test_settings(
        tmp_path,
        resolve_test_database_url(),
        DEMO_MAX_CONCURRENT_PER_SESSION=1,
        DEMO_MAX_CONCURRENT_GLOBAL=1,
    )
    await run_seed(settings=settings, engine=db_engine, storage=storage)
    emitted = asyncio.Event()
    cancelled = asyncio.Event()
    disconnect_flag = False

    async def _fake_is_disconnected(self: StarletteRequest) -> bool:  # noqa: ARG001
        return disconnect_flag

    app = create_app(
        settings,
        engine=db_engine,
        storage=storage,
        start_job_runner=False,
    )
    try:
        async with app.router.lifespan_context(app):
            app.state.chat_disconnect_poll_seconds = 0.02
            limiter: DemoConcurrencyLimiter = app.state.demo_concurrency_limiter

            def _factory(**kwargs: Any) -> RetrievalQAPipeline:
                return _BlockingPartialPipeline(
                    first_token="Partial before drop",  # noqa: S106
                    emitted_event=emitted,
                    cancelled_event=cancelled,
                    **kwargs,
                )

            with (
                patch("provena.api.v1.chat._instantiate_pipeline", side_effect=_factory),
                patch.object(StarletteRequest, "is_disconnected", _fake_is_disconnected),
            ):
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app),
                    base_url="http://test",
                ) as client:
                    demo = (await client.get("/api/v1/demo")).json()
                    headers, _ = await _create_bearer_session(client)
                    conv = (
                        await client.post(
                            f"/api/v1/workspaces/{demo['workspace_id']}/conversations",
                            json={},
                            headers=headers,
                        )
                    ).json()

                    msg_id_holder: list[str] = []

                    async def _consume() -> None:
                        async with client.stream(
                            "POST",
                            f"/api/v1/conversations/{conv['id']}/query",
                            json={"prompt": "Trigger disconnect stream?"},
                            headers=headers,
                        ) as resp:
                            assert resp.status_code == 200
                            buf = ""
                            async for chunk in resp.aiter_text():
                                buf += chunk
                                while "\n\n" in buf:
                                    raw_frame, buf = buf.split("\n\n", 1)
                                    msg_id_holder.extend(
                                        frame["data"]["message_id"]
                                        for frame in parse_sse_frames(raw_frame + "\n\n")
                                        if frame["event"] == "meta"
                                    )

                    stream_task = asyncio.create_task(_consume())
                    await asyncio.wait_for(emitted.wait(), timeout=5.0)
                    assert limiter.global_in_flight == 1
                    disconnect_flag = True
                    await asyncio.wait_for(stream_task, timeout=5.0)

                    assert cancelled.is_set()
                    assert limiter.global_in_flight == 0
                    assert len(msg_id_holder) == 1

                    async with factory() as session:
                        row = await session.get(Message, UUID(msg_id_holder[0]))
                        assert row is not None
                        assert row.status == "stopped"
                        assert row.content_markdown == "Partial before drop"
    finally:
        await _truncate_all(factory)


async def test_failover_toast_mid_stream_error_and_secret_scrubbed_trace_replay(
    tmp_path: Path,
    db_engine: AsyncEngine,
) -> None:
    secret_key = "sk-test-secret-must-be-scrubbed-123456"  # noqa: S105
    settings = make_chat_test_settings(tmp_path, resolve_test_database_url())
    factory = create_session_factory(db_engine)
    failover = FailoverEvent(
        from_provider="gemini",
        to_provider="openrouter",
        reason_code="rate_limited",
        message="Primary 429; failing over to backup.",
    )
    router = CountingFakeRouter(
        chat_responses=_make_scripted_agent_responses(
            answer_markdown="Ceiling is BDT 75 lakh [[c1]].",
            citation_keys=["c1"],
            secret_note=secret_key,
        ),
        emit_failover=failover,
    )
    app = create_app(
        settings,
        engine=db_engine,
        storage=LocalObjectStorage(tmp_path),
        model_router=router,  # type: ignore[arg-type]
        start_job_runner=False,
    )
    try:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://test",
            ) as client,
        ):
            headers, _ = await _create_bearer_session(client)
            ws_id = await _create_workspace(client, headers, "Failover WS")
            await _seed_searchable_workspace_doc(
                factory, settings=settings, workspace_id=UUID(ws_id)
            )
            conv = (
                await client.post(
                    f"/api/v1/workspaces/{ws_id}/conversations", json={}, headers=headers
                )
            ).json()

            with registered_secret(secret_key):
                ok_resp = await client.post(
                    f"/api/v1/conversations/{conv['id']}/query",
                    json={"prompt": "What is the loan ceiling?"},
                    headers=headers,
                )
            assert ok_resp.status_code == 200
            frames = parse_sse_frames(ok_resp.text)
            failover_frames = [f for f in frames if f["event"] == "failover_toast"]
            assert len(failover_frames) == 1
            assert failover_frames[0]["data"]["from_provider"] == "gemini"
            assert failover_frames[0]["data"]["to_provider"] == "openrouter"
            assert secret_key not in ok_resp.text

            msg_id = frames[0]["data"]["message_id"]
            trace_resp = await client.get(f"/api/v1/messages/{msg_id}/trace", headers=headers)
            assert trace_resp.status_code == 200
            trace_data = trace_resp.json()
            assert trace_data["message_id"] == msg_id
            orders = [s["step_order"] for s in trace_data["steps"]]
            assert orders == sorted(orders)
            assert secret_key not in trace_resp.text

            # Already completed message stop returns actual status cleanly.
            stop_done = await client.post(f"/api/v1/messages/{msg_id}/stop", headers=headers)
            assert stop_done.status_code == 200
            assert stop_done.json()["status"] == "complete"

            # Mid-stream ALL_PROVIDERS_RATE_LIMITED emits SSE error with retry_after_seconds.
            err_router = CountingFakeRouter(
                raise_on_chat=AllProvidersRateLimitedError(retry_after_seconds=33)
            )
            app.state.model_router = err_router
            err_resp = await client.post(
                f"/api/v1/conversations/{conv['id']}/query",
                json={"prompt": "Trigger rate limit mid-stream?"},
                headers=headers,
            )
            assert err_resp.status_code == 200
            err_frames = parse_sse_frames(err_resp.text)
            assert err_frames[0]["event"] == "meta"
            assert err_frames[-1]["event"] == "error"
            assert err_frames[-1]["data"]["code"] == ErrorCode.ALL_PROVIDERS_RATE_LIMITED.value
            assert err_frames[-1]["data"]["retry_after_seconds"] == 33
            assert err_frames[-1]["data"]["partial_saved"] is False
    finally:
        await _truncate_all(factory)


async def test_cookie_mode_csrf_rejects_mismatched_origin_on_chat_mutations(
    tmp_path: Path,
    db_engine: AsyncEngine,
) -> None:
    settings = make_chat_test_settings(
        tmp_path,
        resolve_test_database_url(),
        AUTH_TRANSPORT="cookie",
        PUBLIC_FRONTEND_ORIGIN="http://localhost:3000",
    )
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
            good_origin = {"Origin": "http://localhost:3000"}
            bad_origin = {"Origin": "https://evil.example"}

            sess = await client.post("/api/v1/auth/session", headers=good_origin)
            assert sess.status_code == 200
            assert SESSION_COOKIE_NAME in sess.cookies

            ws_resp = await client.post(
                "/api/v1/workspaces", json={"name": "CSRF WS"}, headers=good_origin
            )
            assert ws_resp.status_code == 201
            ws_id = ws_resp.json()["id"]

            conv_resp = await client.post(
                f"/api/v1/workspaces/{ws_id}/conversations", json={}, headers=good_origin
            )
            assert conv_resp.status_code == 201
            conv_id = conv_resp.json()["id"]

            for method, path, body in (
                ("POST", f"/api/v1/workspaces/{ws_id}/conversations", {}),
                ("PATCH", f"/api/v1/conversations/{conv_id}", {"title": "Blocked"}),
                ("POST", f"/api/v1/conversations/{conv_id}/query", {"prompt": "Hello?"}),
                ("POST", f"/api/v1/messages/{uuid4()}/stop", None),
                ("DELETE", f"/api/v1/conversations/{conv_id}", None),
            ):
                resp = await client.request(method, path, json=body, headers=bad_origin)
                assert resp.status_code == 403, f"Expected 403 CSRF reject for {method} {path}"
                assert resp.json()["code"] == ErrorCode.FORBIDDEN.value
    finally:
        await _truncate_all(factory)


async def test_scope_document_ids_blocks_cross_workspace_ids(
    tmp_path: Path,
    db_engine: AsyncEngine,
) -> None:
    settings = make_chat_test_settings(tmp_path, resolve_test_database_url())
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
            headers, _ = await _create_bearer_session(client)
            ws_1 = await _create_workspace(client, headers, "WS1")
            ws_2 = await _create_workspace(client, headers, "WS2")
            doc_ws2, _, _ = await _seed_searchable_workspace_doc(
                factory, settings=settings, workspace_id=UUID(ws_2)
            )

            resp = await client.post(
                f"/api/v1/workspaces/{ws_1}/conversations",
                json={"scope_mode": "documents", "scope_document_ids": [str(doc_ws2)]},
                headers=headers,
            )
            assert resp.status_code == 422
            assert resp.json()["code"] == ErrorCode.VALIDATION_ERROR.value
    finally:
        await _truncate_all(factory)


async def test_chat_sse_emits_comment_keepalive_not_non_contract_heartbeat(
    tmp_path: Path,
    db_engine: AsyncEngine,
) -> None:
    settings = make_chat_test_settings(tmp_path, resolve_test_database_url())
    emitted = asyncio.Event()
    cancelled = asyncio.Event()
    app = create_app(
        settings,
        engine=db_engine,
        storage=LocalObjectStorage(tmp_path),
        start_job_runner=False,
    )
    factory = create_session_factory(db_engine)
    try:
        async with app.router.lifespan_context(app):
            app.state.chat_heartbeat_interval_seconds = 0.05
            app.state.chat_disconnect_poll_seconds = 0.02

            def _factory(**kwargs: Any) -> RetrievalQAPipeline:
                return _BlockingPartialPipeline(
                    first_token="Wait...",  # noqa: S106
                    emitted_event=emitted,
                    cancelled_event=cancelled,
                    **kwargs,
                )

            with patch("provena.api.v1.chat._instantiate_pipeline", side_effect=_factory):
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app),
                    base_url="http://test",
                ) as client:
                    headers, _ = await _create_bearer_session(client)
                    ws_id = await _create_workspace(client, headers, "Keepalive WS")
                    await _seed_searchable_workspace_doc(
                        factory, settings=settings, workspace_id=UUID(ws_id)
                    )
                    conv = (
                        await client.post(
                            f"/api/v1/workspaces/{ws_id}/conversations", json={}, headers=headers
                        )
                    ).json()

                    raw_chunks: list[str] = []
                    msg_id_holder: list[str] = []

                    async def _consume() -> None:
                        async with client.stream(
                            "POST",
                            f"/api/v1/conversations/{conv['id']}/query",
                            json={"prompt": "Wait for keepalive?"},
                            headers=headers,
                        ) as resp:
                            assert resp.status_code == 200
                            async for chunk in resp.aiter_text():
                                raw_chunks.append(chunk)
                                msg_id_holder.extend(
                                    frame["data"]["message_id"]
                                    for frame in parse_sse_frames(chunk)
                                    if frame["event"] == "meta"
                                )

                    stream_task = asyncio.create_task(_consume())
                    await asyncio.wait_for(emitted.wait(), timeout=5.0)
                    registry = app.state.chat_cancellation_registry
                    assert registry.active_count == 1
                    active_msg_id = str(next(iter(registry._handles)))  # noqa: SLF001
                    await asyncio.sleep(0.15)
                    stop = await client.post(
                        f"/api/v1/messages/{active_msg_id}/stop", headers=headers
                    )
                    assert stop.status_code == 200
                    await asyncio.wait_for(stream_task, timeout=5.0)

                    joined = "".join(raw_chunks)
                    assert ": keepalive\n\n" in joined
                    assert "event: heartbeat" not in joined
                    assert msg_id_holder == [active_msg_id]
    finally:
        await _truncate_all(factory)
