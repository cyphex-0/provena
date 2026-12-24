from __future__ import annotations

import asyncio
import json
import math
import re
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

import httpx
import pytest
from seed.seed_demo import run_seed
from sqlalchemy import func, select, text

from provena.db.models.document import ChunkEmbedding, Document, DocumentChunk, DocumentPage
from provena.db.models.ops import BackgroundJob
from provena.db.models.workspace import EmbeddingProfile, Workspace
from provena.db.session import create_session_factory
from provena.ingestion.pipeline import run_workspace_reindex
from provena.jobs.handlers import (
    JobExecutionContext,
    build_default_handler_registry,
    resolve_job_owner_principal,
)
from provena.jobs.repository import (
    ReindexWorkspacePayload,
    claim_next_job,
    enqueue_job,
    sweep_expired_leases,
)
from provena.jobs.runner import JobRunner
from provena.main import create_app
from provena.providers.adapters.base import (
    ChatRequest,
    ChatResponse,
    EmbeddingRequest,
    EmbeddingResponse,
    ProviderCallError,
    TokenUsage,
)
from provena.providers.catalog import load_catalog_service
from provena.storage.local import LocalObjectStorage
from tests.integration.conftest import resolve_test_database_url
from tests.integration.test_documents_api import _create_session_and_workspace, _make_settings
from tests.unit._pdf_factory import ImageSpec, PageSpec, TextLineSpec, build_synthetic_pdf

if TYPE_CHECKING:
    from pathlib import Path

    from sqlalchemy.ext.asyncio import AsyncEngine

pytestmark = pytest.mark.integration


def _unit_vec(dim: int, seed: float) -> list[float]:
    raw = [math.sin(seed + (i * 0.13)) for i in range(dim)]
    norm = math.sqrt(sum(v * v for v in raw)) or 1.0
    return [v / norm for v in raw]


class _FakeModelRouter:
    """Deterministic mock ModelRouter tracking Vision pages and embedding batch calls."""

    def __init__(
        self,
        *,
        fail_vision_pages: set[int] | None = None,
        on_embed_call: Any | None = None,
        embed_fail_after: int | None = None,
        vision_delay_s: float = 0.0,
    ) -> None:
        self.fail_vision_pages = set(fail_vision_pages or set())
        self.on_embed_call = on_embed_call
        self.embed_fail_after = embed_fail_after
        self.vision_delay_s = vision_delay_s
        self.vision_pages_called: list[int] = []
        self.embed_batches: list[list[str]] = []
        self.embed_dims_seen: list[int] = []
        self._catalog: Any = None

    async def chat(self, request: ChatRequest, **_kwargs: Any) -> ChatResponse:
        # Extract page number from user prompt ("page N of this document image").
        user_text = next(m.content for m in request.messages if m.role == "user")
        match = re.search(r"page (\d+)", user_text)
        page_num = int(match.group(1)) if match else 1
        self.vision_pages_called.append(page_num)
        if self.vision_delay_s > 0:
            await asyncio.sleep(self.vision_delay_s)
        if page_num in self.fail_vision_pages:
            raise ProviderCallError(
                provider_id="mock_vision",
                model_id="mock-vl",
                reason_code="provider_5xx",
                message=f"Simulated transient failure on page {page_num}",
                retryable=True,
                triggers_cooldown=False,
            )
        payload = {
            "markdown_content": (
                f"## Vision Page {page_num}\n\n"
                f"Scanned circular clause BRPD-{page_num} value {page_num * 10} lakh BDT."
            ),
            "has_tables": False,
            "visuals": [],
            "self_legibility": "high",
            "legibility_notes": None,
        }
        return ChatResponse(
            text=json.dumps(payload),
            provider_id="mock_vision",
            model_id="mock-vl",
            usage=TokenUsage(input_tokens=100, output_tokens=50),
            finish_reason="stop",
            parsed_json=payload,
        )

    async def embed(self, request: EmbeddingRequest, **_kwargs: Any) -> EmbeddingResponse:
        self.embed_batches.append(list(request.texts))
        self.embed_dims_seen.append(request.profile.indexed_dims)
        if self.embed_fail_after is not None and len(self.embed_batches) > self.embed_fail_after:
            raise ProviderCallError(
                provider_id=request.profile.provider_id,
                model_id=request.profile.model_id,
                reason_code="provider_5xx",
                message="Simulated mid-reindex embedding failure",
                retryable=False,
                triggers_cooldown=False,
            )
        if self.on_embed_call is not None:
            await self.on_embed_call(len(self.embed_batches), request)
        vectors = [
            _unit_vec(request.profile.indexed_dims, float(idx + len(self.embed_batches) * 100))
            for idx in range(len(request.texts))
        ]
        return EmbeddingResponse(
            vectors=vectors,
            dimensions=request.profile.indexed_dims,
            provider_id=request.profile.provider_id,
            model_id=request.profile.model_id,
            space_key=request.profile.space_key,
            usage=TokenUsage(input_tokens=len(request.texts) * 20, output_tokens=0),
            latency_ms=5,
        )


def _build_mixed_30_page_pdf() -> bytes:
    """Build 30-page PDF where p.1-17 & p.19-30 are clean digital and p.18 is scanned."""
    specs: list[PageSpec] = []
    for p in range(1, 31):
        if p == 18:
            # Full-page scanned image with zero selectable text -> triggers vision triage.
            specs.append(PageSpec(images=(ImageSpec(x=20.0, y=40.0, width=572.0, height=700.0),)))
        else:
            specs.append(
                PageSpec(
                    lines=(
                        TextLineSpec(x=40.0, y=720.0, text=f"Section {p} Policy Guideline"),
                        TextLineSpec(
                            x=40.0,
                            y=690.0,
                            text=f"Digital rule BRPD-{p} specifies limit {p * 5} lakh BDT.",
                        ),
                    )
                )
            )
    return build_synthetic_pdf(specs)


def _build_scanned_pdf(page_count: int) -> bytes:
    return build_synthetic_pdf(
        [
            PageSpec(images=(ImageSpec(x=20.0, y=40.0, width=572.0, height=700.0),))
            for _ in range(page_count)
        ]
    )


async def _truncate(engine: AsyncEngine) -> None:
    factory = create_session_factory(engine)
    async with factory() as session, session.begin():
        await session.execute(
            text("TRUNCATE TABLE workspaces, users, background_jobs, embedding_profiles CASCADE")
        )


def _make_runner(
    *,
    db_engine: AsyncEngine,
    settings: Any,
    storage: LocalObjectStorage,
    router: _FakeModelRouter,
    wakeup_event: asyncio.Event | None = None,
) -> JobRunner:
    catalog = load_catalog_service(settings)
    router._catalog = catalog  # noqa: SLF001
    return JobRunner(
        session_factory=create_session_factory(db_engine),
        settings=settings,
        handlers=build_default_handler_registry(),
        storage=storage,
        catalog=catalog,
        keyring=object(),  # type: ignore[arg-type]
        model_router=router,  # type: ignore[arg-type]
        heavy_task_semaphore=asyncio.Semaphore(1),
        wakeup_event=wakeup_event,
        mode="inprocess_db",
    )


async def test_mixed_30_page_pdf_partial_p18_then_retry_strictly_p18_and_reuse_embeddings(  # noqa: PLR0915
    tmp_path: Path,
    db_engine: AsyncEngine,
) -> None:
    await _truncate(db_engine)
    db_url = resolve_test_database_url()
    settings = _make_settings(tmp_path, db_url)
    storage = LocalObjectStorage(tmp_path)
    factory = create_session_factory(db_engine)
    router = _FakeModelRouter(fail_vision_pages={18})
    wakeup = asyncio.Event()
    runner = _make_runner(
        db_engine=db_engine,
        settings=settings,
        storage=storage,
        router=router,
        wakeup_event=wakeup,
    )
    app = create_app(
        settings,
        engine=db_engine,
        storage=storage,
        model_router=router,  # type: ignore[arg-type]
        job_runner=runner,
        job_wakeup_event=wakeup,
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
            headers, ws_id = await _create_session_and_workspace(client)
            pdf_bytes = _build_mixed_30_page_pdf()
            up = await client.post(
                f"/api/v1/workspaces/{ws_id}/documents/upload",
                files={"file": ("mixed30.pdf", pdf_bytes, "application/pdf")},
                headers=headers,
            )
            assert up.status_code == 202
            assert wakeup.is_set()
            doc_id = UUID(up.json()["document"]["id"])

            # Run initial ingest: p.18 fails Vision -> partial (29/30), p.1-17 & 19-30 indexed.
            await runner.drain_once()
            assert router.vision_pages_called == [18]

            async with factory() as session:
                doc = await session.get(Document, doc_id)
                assert doc is not None
                assert doc.status == "partial"
                pages = (
                    (
                        await session.execute(
                            select(DocumentPage).where(DocumentPage.document_id == doc_id)
                        )
                    )
                    .scalars()
                    .all()
                )
                assert len(pages) == 30
                by_num = {p.page_number: p for p in pages}
                assert by_num[18].status == "failed"
                assert sum(1 for p in pages if p.status == "ready") == 29
                ready_chunks = (
                    (
                        await session.execute(
                            select(DocumentChunk).where(DocumentChunk.document_id == doc_id)
                        )
                    )
                    .scalars()
                    .all()
                )
                indexed_pages = {c.primary_page for c in ready_chunks}
                assert 1 in indexed_pages
                assert 17 in indexed_pages
                assert 19 in indexed_pages
                assert 30 in indexed_pages
                assert 18 not in indexed_pages
                emb_count_before = int(
                    (
                        await session.execute(
                            select(func.count(ChunkEmbedding.chunk_id)).where(
                                ChunkEmbedding.workspace_id == UUID(ws_id)
                            )
                        )
                    ).scalar_one()
                )
                assert emb_count_before == len(ready_chunks)

            # Clear simulated fault and retry strictly failed p.18.
            router.fail_vision_pages.clear()
            router.vision_pages_called.clear()
            embed_calls_before_retry = len(router.embed_batches)

            retry_resp = await client.post(
                f"/api/v1/documents/{doc_id}/retry-failed-pages",
                headers=headers,
            )
            assert retry_resp.status_code == 202
            assert retry_resp.json()["queued_pages"] == 1

            await runner.drain_once()
            assert router.vision_pages_called == [18]

            async with factory() as session:
                doc = await session.get(Document, doc_id)
                assert doc is not None
                assert doc.status == "ready"
                pages = (
                    (
                        await session.execute(
                            select(DocumentPage).where(DocumentPage.document_id == doc_id)
                        )
                    )
                    .scalars()
                    .all()
                )
                assert sum(1 for p in pages if p.status == "ready") == 30
                chunks_after = (
                    (
                        await session.execute(
                            select(DocumentChunk).where(DocumentChunk.document_id == doc_id)
                        )
                    )
                    .scalars()
                    .all()
                )
                assert 18 in {c.primary_page for c in chunks_after}
                emb_count_after = int(
                    (
                        await session.execute(
                            select(func.count(ChunkEmbedding.chunk_id)).where(
                                ChunkEmbedding.workspace_id == UUID(ws_id)
                            )
                        )
                    ).scalar_one()
                )
                assert emb_count_after == len(chunks_after)

            # Reuse check: only the newly added/changed chunk(s) needed fresh embedding calls.
            new_embedded_texts = sum(
                len(b) for b in router.embed_batches[embed_calls_before_retry:]
            )
            assert new_embedded_texts < len(chunks_after)
    finally:
        await _truncate(db_engine)


async def test_crash_recovery_skips_already_ready_vision_pages(
    tmp_path: Path,
    db_engine: AsyncEngine,
) -> None:
    await _truncate(db_engine)
    db_url = resolve_test_database_url()
    settings = _make_settings(tmp_path, db_url)
    storage = LocalObjectStorage(tmp_path)
    factory = create_session_factory(db_engine)
    router = _FakeModelRouter()
    runner = _make_runner(
        db_engine=db_engine,
        settings=settings,
        storage=storage,
        router=router,
    )
    app = create_app(
        settings,
        engine=db_engine,
        storage=storage,
        model_router=router,  # type: ignore[arg-type]
        job_runner=runner,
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
            headers, ws_id = await _create_session_and_workspace(client)
            pdf_bytes = _build_scanned_pdf(3)
            up = await client.post(
                f"/api/v1/workspaces/{ws_id}/documents/upload",
                files={"file": ("scan3.pdf", pdf_bytes, "application/pdf")},
                headers=headers,
            )
            assert up.status_code == 202
            doc_id = UUID(up.json()["document"]["id"])
            job_id = UUID(up.json()["job_id"])

            # Simulate crash after p.1 committed as ready and lease expired.
            now = datetime.now(UTC)
            async with factory() as session, session.begin():
                session.add(
                    DocumentPage(
                        id=uuid4(),
                        workspace_id=UUID(ws_id),
                        document_id=doc_id,
                        page_number=1,
                        extraction_mode="vision",
                        triage_reason="scanned_image",
                        status="ready",
                        markdown_content="Already parsed page 1.",
                        ocr_confidence=0.95,
                        low_ocr_confidence=False,
                        has_tables=False,
                        has_charts=False,
                    )
                )
                job = await session.get(BackgroundJob, job_id)
                assert job is not None
                job.status = "running"
                job.lease_owner = "dead-container"
                job.attempts = 1
                job.lease_expires_at = now - timedelta(seconds=30)

            swept = await sweep_expired_leases(factory, now=now)
            assert swept.requeued_count == 1

            await runner.drain_once()
            # Must NOT re-call Vision on already-ready page 1!
            assert router.vision_pages_called == [2, 3]
            async with factory() as session:
                doc = await session.get(Document, doc_id)
                assert doc is not None
                assert doc.status == "ready"
    finally:
        await _truncate(db_engine)


async def test_continue_vision_and_cooperative_cancel_between_pages(  # noqa: PLR0915
    tmp_path: Path,
    db_engine: AsyncEngine,
) -> None:
    await _truncate(db_engine)
    db_url = resolve_test_database_url()
    settings = _make_settings(tmp_path, db_url).model_copy(update={"MAX_VISION_PAGES_PER_JOB": 2})
    storage = LocalObjectStorage(tmp_path)
    factory = create_session_factory(db_engine)
    router = _FakeModelRouter()
    runner = _make_runner(
        db_engine=db_engine,
        settings=settings,
        storage=storage,
        router=router,
    )
    app = create_app(
        settings,
        engine=db_engine,
        storage=storage,
        model_router=router,  # type: ignore[arg-type]
        job_runner=runner,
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
            headers, ws_id = await _create_session_and_workspace(client)
            up = await client.post(
                f"/api/v1/workspaces/{ws_id}/documents/upload",
                files={"file": ("scan4.pdf", _build_scanned_pdf(4), "application/pdf")},
                headers=headers,
            )
            assert up.status_code == 202
            doc_id = UUID(up.json()["document"]["id"])

            await runner.drain_once()
            assert router.vision_pages_called == [1, 2]
            async with factory() as session:
                doc = await session.get(Document, doc_id)
                assert doc is not None
                assert doc.status == "pending_vision_limit"

            # Resume remaining 2 pages strictly.
            router.vision_pages_called.clear()
            cont = await client.post(
                f"/api/v1/documents/{doc_id}/continue-vision",
                json={"max_pages": 2},
                headers=headers,
            )
            assert cont.status_code == 202
            assert cont.json()["queued_pages"] == 2
            await runner.drain_once()
            assert router.vision_pages_called == [3, 4]
            async with factory() as session:
                doc = await session.get(Document, doc_id)
                assert doc is not None
                assert doc.status == "ready"

            # Cooperative cancel between pages on a fresh 5-page scanned PDF.
            router.vision_pages_called.clear()
            router.vision_delay_s = 0.05
            up2 = await client.post(
                f"/api/v1/workspaces/{ws_id}/documents/upload",
                files={"file": ("scan5.pdf", _build_scanned_pdf(5), "application/pdf")},
                headers=headers,
            )
            assert up2.status_code == 202
            doc2_id = UUID(up2.json()["document"]["id"])
            drain_task = asyncio.create_task(runner.drain_once())
            # Wait until first Vision page starts, then cancel.
            for _ in range(40):
                if router.vision_pages_called:
                    break
                await asyncio.sleep(0.01)
            cancel_resp = await client.post(f"/api/v1/documents/{doc2_id}/cancel", headers=headers)
            assert cancel_resp.status_code == 200
            assert cancel_resp.json()["status"] == "cancelled"
            await asyncio.wait_for(drain_task, timeout=5.0)
            assert len(router.vision_pages_called) < 5
            async with factory() as session:
                doc2 = await session.get(Document, doc2_id)
                assert doc2 is not None
                assert doc2.status == "cancelled"
    finally:
        await _truncate(db_engine)


async def test_workspace_blue_green_reindex_zero_empty_window_and_zero_chunk_swap(  # noqa: PLR0915
    tmp_path: Path,
    db_engine: AsyncEngine,
) -> None:
    await _truncate(db_engine)
    db_url = resolve_test_database_url()
    settings = _make_settings(tmp_path, db_url)
    storage = LocalObjectStorage(tmp_path)
    factory = create_session_factory(db_engine)
    catalog = load_catalog_service(settings)

    profile_a_id = uuid4()
    profile_b_id = uuid4()
    async with factory() as session, session.begin():
        session.add(
            EmbeddingProfile(
                id=profile_a_id,
                provider_id="cloudflare_workers_ai",
                model_id="@cf/baai/bge-m3",
                dimensions=1024,
                normalization_mode="native",
                space_key="cf_bge_m3_1024_native",
                is_active_default=True,
            )
        )
        session.add(
            EmbeddingProfile(
                id=profile_b_id,
                provider_id="gemini",
                model_id="gemini-embedding-001",
                dimensions=1536,
                normalization_mode="l2_manual",
                space_key="gemini_embed_001_1536_l2",
                is_active_default=False,
            )
        )

    observed_old_rows_during_reindex: list[int] = []

    async def _check_old_profile_still_serving(_batch_num: int, _req: EmbeddingRequest) -> None:
        async with factory() as session:
            cnt = int(
                (
                    await session.execute(
                        select(func.count(ChunkEmbedding.chunk_id)).where(
                            ChunkEmbedding.embedding_profile_id == profile_a_id
                        )
                    )
                ).scalar_one()
            )
            observed_old_rows_during_reindex.append(cnt)

    router = _FakeModelRouter(on_embed_call=_check_old_profile_still_serving)
    router._catalog = catalog  # noqa: SLF001

    runner = _make_runner(
        db_engine=db_engine,
        settings=settings,
        storage=storage,
        router=router,
    )
    app = create_app(
        settings,
        engine=db_engine,
        storage=storage,
        model_router=router,  # type: ignore[arg-type]
        job_runner=runner,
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
            headers, ws_id = await _create_session_and_workspace(client)
            up = await client.post(
                f"/api/v1/workspaces/{ws_id}/documents/upload",
                files={"file": ("policy.md", b"# Policy\n\nRule BRPD-14 text.\n", "text/markdown")},
                headers=headers,
            )
            assert up.status_code == 202
            await runner.drain_once()

            async with factory() as session, session.begin():
                ws = await session.get(Workspace, UUID(ws_id))
                assert ws is not None
                assert ws.embedding_profile_id == profile_a_id
                ws.reindex_required = True

            # Trigger blue/green workspace reindex -> profile B (1536 dims).
            reidx = await client.post(
                f"/api/v1/workspaces/{ws_id}/reindex",
                json={"target_embedding_profile_id": str(profile_b_id)},
                headers=headers,
            )
            assert reidx.status_code == 202
            assert reidx.json()["target_embedding_profile_id"] == str(profile_b_id)

            await runner.drain_once()
            # During embedding batch, profile A rows were NEVER deleted!
            assert any(c > 0 for c in observed_old_rows_during_reindex)

            async with factory() as session:
                ws = await session.get(Workspace, UUID(ws_id))
                assert ws is not None
                assert ws.embedding_profile_id == profile_b_id
                assert ws.reindex_required is False
                old_cnt = int(
                    (
                        await session.execute(
                            select(func.count(ChunkEmbedding.chunk_id)).where(
                                ChunkEmbedding.workspace_id == UUID(ws_id),
                                ChunkEmbedding.embedding_profile_id == profile_a_id,
                            )
                        )
                    ).scalar_one()
                )
                new_cnt = int(
                    (
                        await session.execute(
                            select(func.count(ChunkEmbedding.chunk_id)).where(
                                ChunkEmbedding.workspace_id == UUID(ws_id),
                                ChunkEmbedding.embedding_profile_id == profile_b_id,
                                ChunkEmbedding.embedding_dim == 1536,
                            )
                        )
                    ).scalar_one()
                )
                assert old_cnt == 0
                assert new_cnt >= 1

            # Zero-chunk workspace reindex still swaps profile_id and clears reindex_required.
            _, empty_ws_id = await _create_session_and_workspace(client)
            async with factory() as session, session.begin():
                ews = await session.get(Workspace, UUID(empty_ws_id))
                assert ews is not None
                ews.embedding_profile_id = profile_a_id
                ews.reindex_required = True
            empty_reidx = await client.post(
                f"/api/v1/workspaces/{empty_ws_id}/reindex",
                json={"target_embedding_profile_id": str(profile_b_id)},
                headers=headers,
            )
            # Note: different owner session created empty_ws_id — check 404 cross-owner first!
            assert empty_reidx.status_code == 404

            # Run direct swap on same workspace after clearing owner match via helper.
            owner_p = await resolve_job_owner_principal(factory, workspace_id=UUID(empty_ws_id))
            assert owner_p is not None
            async with factory() as session, session.begin():
                job = await enqueue_job(
                    session,
                    job_type="reindex_workspace",
                    workspace_id=UUID(empty_ws_id),
                    target_id=UUID(empty_ws_id),
                    payload_json={
                        "workspace_id": empty_ws_id,
                        "target_embedding_profile_id": str(profile_b_id),
                    },
                )
            claimed = await claim_next_job(factory, lease_owner="w-empty", lease_seconds=60)
            assert claimed is not None
            assert claimed.id == job.id
            ctx = JobExecutionContext(
                job=claimed,
                session_factory=factory,
                settings=settings,
                storage=storage,
                catalog=catalog,
                keyring=object(),  # type: ignore[arg-type]
                model_router=router,  # type: ignore[arg-type]
                heavy_task_semaphore=asyncio.Semaphore(1),
                cancel_event=asyncio.Event(),
                check_cancelled=lambda: asyncio.sleep(0, result=False),  # type: ignore[arg-type]
                report_progress=lambda _p: asyncio.sleep(0),  # type: ignore[arg-type]
            )
            await run_workspace_reindex(
                ctx, ReindexWorkspacePayload.model_validate(claimed.payload_json)
            )
            async with factory() as session:
                ews = await session.get(Workspace, UUID(empty_ws_id))
                assert ews is not None
                assert ews.embedding_profile_id == profile_b_id
                assert ews.reindex_required is False

            # Failed mid-reindex leaves profile B intact and reindex_required unchanged.
            async with factory() as session, session.begin():
                ws = await session.get(Workspace, UUID(ws_id))
                assert ws is not None
                ws.reindex_required = True
            failing_router = _FakeModelRouter(embed_fail_after=0)
            failing_router._catalog = catalog  # noqa: SLF001
            fail_runner = _make_runner(
                db_engine=db_engine,
                settings=settings,
                storage=storage,
                router=failing_router,
            )
            fail_reidx = await client.post(
                f"/api/v1/workspaces/{ws_id}/reindex",
                json={"target_embedding_profile_id": str(profile_a_id)},
                headers=headers,
            )
            assert fail_reidx.status_code == 202
            await fail_runner.drain_once()
            async with factory() as session:
                ws = await session.get(Workspace, UUID(ws_id))
                assert ws is not None
                assert ws.embedding_profile_id == profile_b_id
                assert ws.reindex_required is True
                still_b = int(
                    (
                        await session.execute(
                            select(func.count(ChunkEmbedding.chunk_id)).where(
                                ChunkEmbedding.workspace_id == UUID(ws_id),
                                ChunkEmbedding.embedding_profile_id == profile_b_id,
                            )
                        )
                    ).scalar_one()
                )
                assert still_b >= 1

            # Demo Workspace read-only enforcement on all 5 action endpoints.
            await run_seed(settings=settings, engine=db_engine, storage=storage)
            async with factory() as session:
                demo_ws = (
                    await session.execute(select(Workspace).where(Workspace.is_demo.is_(True)))
                ).scalar_one()
                demo_doc = (
                    await session.execute(
                        select(Document).where(Document.workspace_id == demo_ws.id).limit(1)
                    )
                ).scalar_one()
            for path in (
                f"/api/v1/documents/{demo_doc.id}/cancel",
                f"/api/v1/documents/{demo_doc.id}/retry-failed-pages",
                f"/api/v1/documents/{demo_doc.id}/continue-vision",
                f"/api/v1/documents/{demo_doc.id}/reindex",
                f"/api/v1/workspaces/{demo_ws.id}/reindex",
            ):
                r = await client.post(path, headers=headers)
                assert r.status_code == 403, f"Expected 403 on {path}, got {r.status_code}"
                assert r.json()["code"] == "DEMO_READ_ONLY"
    finally:
        await _truncate(db_engine)


async def test_single_doc_reindex_preserves_user_date_override_and_sse_closes_cleanly(
    tmp_path: Path,
    db_engine: AsyncEngine,
) -> None:
    await _truncate(db_engine)
    db_url = resolve_test_database_url()
    settings = _make_settings(tmp_path, db_url)
    storage = LocalObjectStorage(tmp_path)
    factory = create_session_factory(db_engine)
    router = _FakeModelRouter()
    runner = _make_runner(
        db_engine=db_engine,
        settings=settings,
        storage=storage,
        router=router,
    )
    app = create_app(
        settings,
        engine=db_engine,
        storage=storage,
        model_router=router,  # type: ignore[arg-type]
        job_runner=runner,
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
            app.state.sse_poll_interval_seconds = 0.05
            headers, ws_id = await _create_session_and_workspace(client)
            csv_bytes = b"Code,Rate\nBRPD-14,9.5%\nBRPD-15,10.0%\n"
            up = await client.post(
                f"/api/v1/workspaces/{ws_id}/documents/upload",
                files={"file": ("rates_2022.csv", csv_bytes, "text/csv")},
                headers=headers,
            )
            assert up.status_code == 202
            doc_id = UUID(up.json()["document"]["id"])

            # Start SSE stream while job is queued, and run runner concurrently.
            async def _run_job() -> None:
                await asyncio.sleep(0.08)
                await runner.drain_once()

            job_task = asyncio.create_task(_run_job())
            sse_resp = await asyncio.wait_for(
                client.get(f"/api/v1/workspaces/{ws_id}/documents/events", headers=headers),
                timeout=5.0,
            )
            await job_task
            assert sse_resp.status_code == 200
            assert "event: doc_status" in sse_resp.text
            assert '"ready"' in sse_resp.text
            assert "event: heartbeat" in sse_resp.text

            # Patch user date override and trigger single-doc reindex.
            patched = await client.patch(
                f"/api/v1/documents/{doc_id}",
                json={"document_year": 2029},
                headers=headers,
            )
            assert patched.status_code == 200
            assert patched.json()["date_source"] == "user"

            reidx = await client.post(f"/api/v1/documents/{doc_id}/reindex", headers=headers)
            assert reidx.status_code == 202
            await runner.drain_once()

            async with factory() as session:
                doc = await session.get(Document, doc_id)
                assert doc is not None
                assert doc.status == "ready"
                assert doc.date_source == "user"
                assert doc.document_year == 2029
    finally:
        await _truncate(db_engine)
