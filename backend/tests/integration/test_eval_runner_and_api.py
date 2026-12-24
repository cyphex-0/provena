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
from sqlalchemy import select

from provena.auth.dependencies import SESSION_COOKIE_NAME
from provena.core.config import Settings
from provena.core.errors import AllProvidersRateLimitedError, ErrorCode
from provena.db.models.document import Document
from provena.db.models.eval import EvalCase, EvalRun
from provena.db.models.ops import BackgroundJob
from provena.db.models.workspace import EmbeddingProfile, Workspace
from provena.db.session import create_session_factory
from provena.main import create_app
from provena.providers.adapters.base import ChatRequest, ChatResponse, TokenUsage
from provena.providers.catalog import load_catalog_service
from provena.retrieval.contracts import (
    CitationRecord,
    PipelineContext,
    PipelineEventEmitter,
    PipelineMode,
    PipelineResult,
    RetrievalQAPipeline,
    TraceCollector,
)
from provena.retrieval.hybrid import RetrievedChunk
from provena.storage.local import LocalObjectStorage
from tests.integration.conftest import resolve_test_database_url

if TYPE_CHECKING:
    from pathlib import Path

    from sqlalchemy.ext.asyncio import AsyncEngine

pytestmark = pytest.mark.integration


def _make_settings(tmp_path: Path, db_url: str, **overrides: Any) -> Settings:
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
        "ARGON2_MEMORY_COST_KIB": 8192,
        "ARGON2_TIME_COST": 1,
        "ARGON2_PARALLELISM": 1,
    }
    env.update(overrides)
    return Settings(**env)


class _ScriptedEvalJudgeRouter:
    def __init__(
        self, *, sleep_s: float = 0.0, rate_limit_on_calls: set[int] | None = None
    ) -> None:
        self.sleep_s = sleep_s
        self.rate_limit_on_calls = rate_limit_on_calls or set()
        self.call_count = 0

    async def chat(
        self,
        request: ChatRequest,  # noqa: ARG002
        **kwargs: Any,  # noqa: ARG002
    ) -> ChatResponse:
        self.call_count += 1
        if self.call_count in self.rate_limit_on_calls:
            raise AllProvidersRateLimitedError(retry_after_seconds=10)
        if self.sleep_s > 0:
            await asyncio.sleep(self.sleep_s)
        payload = {
            "claims": [
                {"claim": "Grounded claim.", "supported": True, "reason": "Matches excerpt"}
            ],
            "answer_correctness": 0.9,
            "judge_rationale": "Strong grounded answer.",
        }
        return ChatResponse(
            text=json.dumps(payload),
            provider_id="openrouter",
            model_id="judge-mock",
            usage=TokenUsage(input_tokens=80, output_tokens=40),
            parsed_json=payload,
            latency_ms=10,
            estimated_cost_usd=Decimal("0.000200"),
        )


def _build_fake_pipeline_factory(  # noqa: PLR0913
    *,
    mode: PipelineMode,
    call_log: list[tuple[PipelineMode, str]],
    rate_limit_on_query: dict[str, int] | None = None,
    sleep_s: float = 0.0,
    reported_latency_ms: int = 5,
    doc_id: UUID,
    filename: str,
) -> type[RetrievalQAPipeline]:
    attempts: dict[str, int] = {}

    class _FakePipeline(RetrievalQAPipeline):
        def __init__(self, **kwargs: Any) -> None:  # noqa: ARG002
            self.mode = mode

        async def run(
            self,
            query: str,
            context: PipelineContext,  # noqa: ARG002
            trace: TraceCollector,  # noqa: ARG002
            emit: PipelineEventEmitter | None = None,  # noqa: ARG002
        ) -> PipelineResult:
            attempts[query] = attempts.get(query, 0) + 1
            call_log.append((mode, query))
            if rate_limit_on_query and query in rate_limit_on_query:
                remaining = rate_limit_on_query[query]
                if attempts[query] <= remaining:
                    raise AllProvidersRateLimitedError(retry_after_seconds=15)
            if sleep_s > 0:
                await asyncio.sleep(sleep_s)
            is_unanswerable = "UNANSWERABLE" in query
            if is_unanswerable and mode == "provena":
                return PipelineResult(
                    pipeline_mode=mode,
                    content_markdown="Not found in corpus.",
                    citations=(),
                    retrieved_chunks=(),
                    confidence="not_found",
                    cross_checked_doc_count=0,
                    conflict_status="none",
                    conflict_summary=None,
                    abstained=True,
                    provider_id="openrouter",
                    model_id="mock-model",
                    latency_ms=reported_latency_ms,
                    input_tokens=50,
                    output_tokens=15,
                    estimated_cost_usd=Decimal("0.000300"),
                    failover_events=(),
                    trace_steps=(),
                )
            chunk = RetrievedChunk(
                chunk_id=uuid4(),
                document_id=doc_id,
                document_filename=filename,
                document_date=date(2025, 2, 1),
                document_year=2025,
                doc_type="digital",
                chunk_index=0,
                primary_page=1,
                page_numbers=(1,),
                table_group_id=None,
                section_heading="Summary",
                content="Authoritative excerpt.",
                low_ocr_confidence=False,
                tags=("2025",),
                semantic_distance=0.05,
                fts_score=0.6,
                rrf_score=0.04,
                final_score=0.04,
            )
            cit = CitationRecord(
                citation_key="c1",
                document_id=doc_id,
                document_filename=filename,
                chunk_id=chunk.chunk_id,
                primary_page=1,
                page_numbers=(1,),
                section_heading="Summary",
                excerpt="Authoritative excerpt.",
                low_ocr_confidence=False,
                verified=True,
            )
            return PipelineResult(
                pipeline_mode=mode,
                content_markdown="Grounded answer [[c1]].",
                citations=(cit,),
                retrieved_chunks=(chunk,),
                confidence="high",
                cross_checked_doc_count=1,
                conflict_status="none",
                conflict_summary=None,
                abstained=False,
                provider_id="openrouter",
                model_id="mock-model",
                latency_ms=reported_latency_ms,
                input_tokens=100,
                output_tokens=30,
                estimated_cost_usd=Decimal("0.000500"),
                failover_events=(),
                trace_steps=(),
            )

    return _FakePipeline


def _build_35_cases_payload(filename: str) -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []
    categories = (
        ("single_doc", 10, False),
        ("multi_doc_cross_check", 10, False),
        ("scanned_table", 8, False),
        ("unanswerable", 7, True),
    )
    idx = 1
    for cat, count, abstain in categories:
        for _ in range(count):
            code = f"T-{idx:02d}"
            marker = "UNANSWERABLE" if abstain else "ANSWERABLE"
            cases.append(
                {
                    "case_code": code,
                    "category": cat,
                    "question": f"{code} {marker} question?",
                    "expected_answer": "Not found." if abstain else "Expected grounded value.",
                    "expected_sources": [] if abstain else [{"filename": filename, "pages": [1]}],
                    "should_abstain": abstain,
                }
            )
            idx += 1
    assert len(cases) == 35
    return cases


async def _bootstrap_bearer(client: httpx.AsyncClient) -> dict[str, str]:
    resp = await client.post("/api/v1/auth/session")
    assert resp.status_code == 200
    token = resp.json()["session_token"]
    return {"Authorization": f"Bearer {token}"}


async def _create_ready_workspace(
    session_factory: Any,
    client: httpx.AsyncClient,
    headers: dict[str, str],
) -> tuple[UUID, UUID, str]:
    ws_resp = await client.post("/api/v1/workspaces", json={"name": "Eval WS"}, headers=headers)
    assert ws_resp.status_code == 201
    ws_id = UUID(ws_resp.json()["id"])
    doc_id = uuid4()
    filename = "SME_Loan_Policy_2025.pdf"
    async with session_factory() as db, db.begin():
        profile = (await db.execute(select(EmbeddingProfile).limit(1))).scalar_one()
        ws = await db.get(Workspace, ws_id)
        assert ws is not None
        ws.embedding_profile_id = profile.id
        ws.reindex_required = False
        db.add(
            Document(
                id=doc_id,
                workspace_id=ws_id,
                filename=filename,
                sanitized_filename=filename,
                content_sha256=secrets.token_hex(32),
                mime_type="application/pdf",
                doc_type="digital",
                size_bytes=1234,
                page_count=1,
                status="ready",
                tags=["2025"],
                original_storage_key=f"workspaces/{ws_id}/documents/{doc_id}/{filename}",
            )
        )
    return ws_id, doc_id, filename


async def _drain_runner(app: Any) -> None:
    await app.state.job_runner.drain_once()


async def test_demo_eval_read_compare_and_403_demo_read_only(
    db_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    db_url = resolve_test_database_url()
    settings = _make_settings(tmp_path, db_url)
    storage = LocalObjectStorage(tmp_path / "storage")
    await run_seed(settings=settings, engine=db_engine, storage=storage)
    catalog = load_catalog_service(settings)
    app = create_app(
        settings=settings,
        engine=db_engine,
        storage=storage,
        catalog_service=catalog,
        start_job_runner=False,
    )

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
    ):
        headers = await _bootstrap_bearer(client)
        demo_ws_id = (await client.get("/api/v1/demo")).json()["workspace_id"]
        ds_list = await client.get(
            f"/api/v1/workspaces/{demo_ws_id}/eval/datasets", headers=headers
        )
        assert ds_list.status_code == 200
        datasets = ds_list.json()["items"]
        assert len(datasets) >= 1
        demo_ds_id = datasets[0]["id"]
        assert datasets[0]["is_seeded_demo"] is True

        # Reads, export, runs, and compare succeed cleanly on static pre-P18 seeded Demo fixtures.
        runs_resp = await client.get(f"/api/v1/eval/datasets/{demo_ds_id}/runs", headers=headers)
        assert runs_resp.status_code == 200
        runs = runs_resp.json()["items"]
        assert len(runs) == 2

        baseline_id = next(r["id"] for r in runs if r["pipeline_mode"] == "basic_baseline")
        candidate_id = next(r["id"] for r in runs if r["pipeline_mode"] == "provena")

        detail = await client.get(f"/api/v1/eval/runs/{candidate_id}", headers=headers)
        assert detail.status_code == 200
        result_id = detail.json()["items"][0]["id"]

        cmp_resp = await client.get(
            f"/api/v1/eval/compare?baseline_run_id={baseline_id}&candidate_run_id={candidate_id}",
            headers=headers,
        )
        assert cmp_resp.status_code == 200
        cmp_body = cmp_resp.json()
        assert set(cmp_body["by_category"].keys()) == {
            "single_doc",
            "multi_doc_cross_check",
            "scanned_table",
            "unanswerable",
        }

        exp_json = await client.get(
            f"/api/v1/eval/datasets/{demo_ds_id}/export?format=json", headers=headers
        )
        assert exp_json.status_code == 200
        case_code = exp_json.json()["cases"][0]["case_code"]
        assert case_code == "T-01"

        async with create_session_factory(db_engine)() as db:
            demo_case = (
                await db.execute(
                    select(EvalCase).where(EvalCase.dataset_id == UUID(demo_ds_id)).limit(1)
                )
            ).scalar_one()
            demo_case_id = str(demo_case.id)

        # Every mutating endpoint on seeded Demo returns 403 DEMO_READ_ONLY.
        mut_calls = [
            await client.post(
                f"/api/v1/workspaces/{demo_ws_id}/eval/datasets",
                json={"name": "Blocked"},
                headers=headers,
            ),
            await client.post(
                "/api/v1/eval/datasets/import",
                json={
                    "workspace_id": demo_ws_id,
                    "dataset_id": demo_ds_id,
                    "format": "json",
                    "payload": [],
                },
                headers=headers,
            ),
            await client.post(
                f"/api/v1/eval/datasets/{demo_ds_id}/cases",
                json={
                    "case_code": "X-01",
                    "category": "single_doc",
                    "question": "Q?",
                    "expected_answer": "A.",
                    "expected_sources": [],
                    "should_abstain": False,
                },
                headers=headers,
            ),
            await client.patch(
                f"/api/v1/eval/cases/{demo_case_id}", json={"question": "Changed?"}, headers=headers
            ),
            await client.delete(f"/api/v1/eval/cases/{demo_case_id}", headers=headers),
            await client.post(
                f"/api/v1/eval/datasets/{demo_ds_id}/runs",
                json={"pipeline_mode": "provena"},
                headers=headers,
            ),
            await client.post(f"/api/v1/eval/runs/{candidate_id}/resume", headers=headers),
            await client.post(f"/api/v1/eval/runs/{candidate_id}/cancel", headers=headers),
            await client.patch(
                f"/api/v1/eval/results/{result_id}",
                json={"root_cause_tag": "retrieval", "root_cause_note": "Blocked"},
                headers=headers,
            ),
        ]
        for resp in mut_calls:
            assert resp.status_code == 403, f"Expected 403, got {resp.status_code}: {resp.text}"
            assert resp.json()["code"] == ErrorCode.DEMO_READ_ONLY.value


async def test_35_case_ab_run_pause_resume_compare_latency_and_tagging(  # noqa: PLR0915
    db_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    db_url = resolve_test_database_url()
    settings = _make_settings(tmp_path, db_url)
    storage = LocalObjectStorage(tmp_path / "storage")
    await run_seed(settings=settings, engine=db_engine, storage=storage)
    catalog = load_catalog_service(settings)
    judge_router = _ScriptedEvalJudgeRouter(sleep_s=0.015)

    app = create_app(
        settings=settings,
        engine=db_engine,
        storage=storage,
        catalog_service=catalog,
        model_router=judge_router,  # type: ignore[arg-type]
        start_job_runner=False,
    )

    session_factory = create_session_factory(db_engine)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
    ):
        headers = await _bootstrap_bearer(client)
        other_headers = await _bootstrap_bearer(client)
        ws_id, doc_id, filename = await _create_ready_workspace(session_factory, client, headers)

        # Import 35-case golden dataset via JSON payload.
        cases_payload = _build_35_cases_payload(filename)
        bad_imp = await client.post(
            "/api/v1/eval/datasets/import",
            json={
                "workspace_id": str(ws_id),
                "name": "Bad Import",
                "format": "csv",
                "payload": "case_code,category\nT-01,wrong\n",
            },
            headers=headers,
        )
        assert bad_imp.status_code == 422
        assert bad_imp.json()["code"] == ErrorCode.VALIDATION_ERROR.value
        assert len(bad_imp.json()["details"]) >= 1

        imp_resp = await client.post(
            "/api/v1/eval/datasets/import",
            json={
                "workspace_id": str(ws_id),
                "name": "35-Case Suite",
                "format": "json",
                "payload": {"cases": cases_payload},
            },
            headers=headers,
        )
        assert imp_resp.status_code == 201
        dataset_id = imp_resp.json()["dataset_id"]
        assert imp_resp.json()["imported_count"] == 35

        # Cross-user read/write isolation returns 404.
        assert (
            await client.get(f"/api/v1/eval/datasets/{dataset_id}/runs", headers=other_headers)
        ).status_code == 404

        call_log: list[tuple[PipelineMode, str]] = []
        base_cls = _build_fake_pipeline_factory(
            mode="basic_baseline",
            call_log=call_log,
            reported_latency_ms=5,
            doc_id=doc_id,
            filename=filename,
        )
        prov_cls = _build_fake_pipeline_factory(
            mode="provena",
            call_log=call_log,
            rate_limit_on_query={"T-12 ANSWERABLE question?": 1},
            reported_latency_ms=8,
            doc_id=doc_id,
            filename=filename,
        )

        def _fake_get_pipeline(mode: PipelineMode) -> type[RetrievalQAPipeline]:
            return base_cls if mode == "basic_baseline" else prov_cls

        with patch("provena.evaluation.runner.get_pipeline_class", side_effect=_fake_get_pipeline):
            # 1) Start & finish 35-case basic_baseline run with pacing_delay_ms=10.
            r_base = await client.post(
                f"/api/v1/eval/datasets/{dataset_id}/runs",
                json={"pipeline_mode": "basic_baseline", "pacing_delay_ms": 10},
                headers=headers,
            )
            assert r_base.status_code == 202
            baseline_run_id = r_base.json()["run_id"]
            await _drain_runner(app)

            base_detail = await client.get(
                f"/api/v1/eval/runs/{baseline_run_id}?page_size=50", headers=headers
            )
            assert base_detail.status_code == 200
            base_run = base_detail.json()["run"]
            assert base_run["status"] == "completed"
            assert base_run["completed_cases"] == 35
            # Strict latency separation: avg_inference_latency_ms == 5 (excludes pacing & judge!)
            assert base_run["avg_inference_latency_ms"] == pytest.approx(5.0)
            assert base_run["avg_pacing_delay_ms"] > 0.0
            assert base_run["avg_judge_latency_ms"] > 0.0

            # 2) Start 35-case provena run; simulated 429 on T-12 pauses run cleanly.
            call_log.clear()
            r_prov = await client.post(
                f"/api/v1/eval/datasets/{dataset_id}/runs",
                json={"pipeline_mode": "provena", "pacing_delay_ms": 0},
                headers=headers,
            )
            assert r_prov.status_code == 202
            candidate_run_id = r_prov.json()["run_id"]
            await _drain_runner(app)

            paused_detail = await client.get(
                f"/api/v1/eval/runs/{candidate_run_id}?page_size=50", headers=headers
            )
            assert paused_detail.status_code == 200
            paused_run = paused_detail.json()["run"]
            assert paused_run["status"] == "paused_rate_limit"
            assert paused_run["completed_cases"] == 11

            # Concurrent double-click resume must only enqueue ONE job (second rejected 422).
            res1 = await client.post(
                f"/api/v1/eval/runs/{candidate_run_id}/resume", headers=headers
            )
            res2 = await client.post(
                f"/api/v1/eval/runs/{candidate_run_id}/resume", headers=headers
            )
            assert res1.status_code == 202
            assert res1.json()["remaining_cases"] == 24
            assert res2.status_code == 422

            await _drain_runner(app)

            final_detail = await client.get(
                f"/api/v1/eval/runs/{candidate_run_id}?page_size=50", headers=headers
            )
            assert final_detail.status_code == 200
            final_run = final_detail.json()["run"]
            assert final_run["status"] == "completed"
            assert final_run["completed_cases"] == 35
            assert final_run["avg_inference_latency_ms"] == pytest.approx(8.0)

            # T-01..T-11 were executed STRICTLY ONCE (never re-run on resume).
            counts_by_q: dict[str, int] = {}
            for _m, q in call_log:
                counts_by_q[q] = counts_by_q.get(q, 0) + 1
            for n in range(1, 12):
                assert counts_by_q[f"T-{n:02d} ANSWERABLE question?"] == 1
            # T-12 attempted once before 429 and once after resume; T-13..T-35 strictly once.
            assert counts_by_q["T-12 ANSWERABLE question?"] == 2
            for n in range(13, 29):
                assert counts_by_q[f"T-{n:02d} ANSWERABLE question?"] == 1
            for n in range(29, 36):
                assert counts_by_q[f"T-{n:02d} UNANSWERABLE question?"] == 1

            # 3) A/B Compare returns exact deltas across all 5 metrics and all 4 categories.
            cmp_resp = await client.get(
                f"/api/v1/eval/compare?baseline_run_id={baseline_run_id}&candidate_run_id={candidate_run_id}",
                headers=headers,
            )
            assert cmp_resp.status_code == 200
            cmp_data = cmp_resp.json()
            assert cmp_data["deltas"]["avg_inference_latency_ms"] == pytest.approx(3.0)
            assert cmp_data["deltas"]["abstain_accuracy"] == pytest.approx(7 / 35)
            assert set(cmp_data["by_category"].keys()) == {
                "single_doc",
                "multi_doc_cross_check",
                "scanned_table",
                "unanswerable",
            }
            assert cmp_data["by_category"]["unanswerable"]["case_count"] == 7
            assert cmp_data["by_category"]["unanswerable"]["candidate"]["abstain_accuracy"] == 1.0
            assert cmp_data["by_category"]["unanswerable"]["baseline"]["abstain_accuracy"] == 0.0

            # 4) PATCH /eval/results/{id} persists root_cause_tag & note.
            first_result_id = final_detail.json()["items"][0]["id"]
            tag_resp = await client.patch(
                f"/api/v1/eval/results/{first_result_id}",
                json={"root_cause_tag": "retrieval", "root_cause_note": "Missed annexure."},
                headers=headers,
            )
            assert tag_resp.status_code == 200
            assert tag_resp.json()["root_cause_tag"] == "retrieval"
            assert tag_resp.json()["root_cause_note"] == "Missed annexure."

            bad_tag = await client.patch(
                f"/api/v1/eval/results/{first_result_id}",
                json={"root_cause_tag": "invalid_tag"},
                headers=headers,
            )
            assert bad_tag.status_code == 422


async def test_eval_cancel_syncs_job_and_run_status_plus_guards_and_csrf(  # noqa: PLR0915
    db_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    db_url = resolve_test_database_url()
    settings = _make_settings(tmp_path, db_url, AUTH_TRANSPORT="cookie")
    storage = LocalObjectStorage(tmp_path / "storage")
    await run_seed(settings=settings, engine=db_engine, storage=storage)
    catalog = load_catalog_service(settings)
    app = create_app(
        settings=settings,
        engine=db_engine,
        storage=storage,
        catalog_service=catalog,
        model_router=_ScriptedEvalJudgeRouter(),  # type: ignore[arg-type]
        start_job_runner=False,
    )
    origin_hdr = {"Origin": "http://localhost:3000"}
    session_factory = create_session_factory(db_engine)

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
    ):
        boot = await client.post("/api/v1/auth/session", headers=origin_hdr)
        assert boot.status_code == 200
        assert SESSION_COOKIE_NAME in client.cookies

        # Cookie-mode CSRF rejects missing Origin on mutating eval endpoint.
        ws_resp = await client.post(
            "/api/v1/workspaces", json={"name": "Empty WS"}, headers=origin_hdr
        )
        ws_id = UUID(ws_resp.json()["id"])
        assert (
            await client.post(
                f"/api/v1/workspaces/{ws_id}/eval/datasets", json={"name": "NoOrigin"}
            )
        ).status_code == 403

        ds_resp = await client.post(
            f"/api/v1/workspaces/{ws_id}/eval/datasets",
            json={"name": "Cancel Suite"},
            headers=origin_hdr,
        )
        assert ds_resp.status_code == 201
        ds_id = ds_resp.json()["id"]

        case_resp = await client.post(
            f"/api/v1/eval/datasets/{ds_id}/cases",
            json={
                "case_code": "T-01",
                "category": "single_doc",
                "question": "Q1?",
                "expected_answer": "A1.",
                "expected_sources": [{"filename": "Doc.pdf", "pages": [1]}],
                "should_abstain": False,
            },
            headers=origin_hdr,
        )
        assert case_resp.status_code == 201

        # Empty workspace returns 409 WORKSPACE_EMPTY.
        empty_run = await client.post(
            f"/api/v1/eval/datasets/{ds_id}/runs",
            json={"pipeline_mode": "provena"},
            headers=origin_hdr,
        )
        assert empty_run.status_code == 409
        assert empty_run.json()["code"] == ErrorCode.WORKSPACE_EMPTY.value

        # Add ready doc, then set reindex_required=True -> 409 REINDEX_REQUIRED.
        doc_id = uuid4()
        async with session_factory() as db, db.begin():
            ws = await db.get(Workspace, ws_id)
            assert ws is not None
            ws.reindex_required = True
            db.add(
                Document(
                    id=doc_id,
                    workspace_id=ws_id,
                    filename="Doc.pdf",
                    sanitized_filename="Doc.pdf",
                    content_sha256=secrets.token_hex(32),
                    mime_type="application/pdf",
                    doc_type="digital",
                    size_bytes=512,
                    page_count=1,
                    status="ready",
                    original_storage_key=f"workspaces/{ws_id}/documents/{doc_id}/Doc.pdf",
                )
            )

        reindex_run = await client.post(
            f"/api/v1/eval/datasets/{ds_id}/runs",
            json={"pipeline_mode": "provena"},
            headers=origin_hdr,
        )
        assert reindex_run.status_code == 409
        assert reindex_run.json()["code"] == ErrorCode.REINDEX_REQUIRED.value

        # Clear reindex_required, start run, cancel while queued -> both run and job cancelled.
        async with session_factory() as db, db.begin():
            ws = await db.get(Workspace, ws_id)
            assert ws is not None
            ws.reindex_required = False

        # Reject half-specified judge model/provider pair.
        half_judge = await client.post(
            f"/api/v1/eval/datasets/{ds_id}/runs",
            json={"pipeline_mode": "provena", "judge_provider_id": "openrouter"},
            headers=origin_hdr,
        )
        assert half_judge.status_code == 422

        run_resp = await client.post(
            f"/api/v1/eval/datasets/{ds_id}/runs",
            json={"pipeline_mode": "provena"},
            headers=origin_hdr,
        )
        assert run_resp.status_code == 202
        run_id = UUID(run_resp.json()["run_id"])
        job_id = UUID(run_resp.json()["job_id"])

        cancel_resp = await client.post(f"/api/v1/eval/runs/{run_id}/cancel", headers=origin_hdr)
        assert cancel_resp.status_code == 200
        assert cancel_resp.json()["status"] == "cancelled"

        async with session_factory() as db:
            run_row = await db.get(EvalRun, run_id)
            job_row = await db.get(BackgroundJob, job_id)
            assert run_row is not None
            assert run_row.status == "cancelled"
            assert job_row is not None
            assert job_row.status == "cancelled"

        # In-flight cancellation syncs both eval_runs.status and background_jobs.status.
        run2_resp = await client.post(
            f"/api/v1/eval/datasets/{ds_id}/runs",
            json={"pipeline_mode": "provena"},
            headers=origin_hdr,
        )
        assert run2_resp.status_code == 202
        run2_id = UUID(run2_resp.json()["run_id"])
        job2_id = UUID(run2_resp.json()["job_id"])

        # Add a second case so cancellation can happen after T-01 checkpoint.
        await client.post(
            f"/api/v1/eval/datasets/{ds_id}/cases",
            json={
                "case_code": "T-02",
                "category": "single_doc",
                "question": "Q2?",
                "expected_answer": "A2.",
                "expected_sources": [{"filename": "Doc.pdf", "pages": [1]}],
                "should_abstain": False,
            },
            headers=origin_hdr,
        )

        # Ensure workspace has embedding_profile_id for runner.
        async with session_factory() as db, db.begin():
            profile = (await db.execute(select(EmbeddingProfile).limit(1))).scalar_one()
            ws = await db.get(Workspace, ws_id)
            assert ws is not None
            ws.embedding_profile_id = profile.id

        # Simulate cancel requested during T-01 before T-02 runs.
        async def _cancel_during_first() -> PipelineResult:
            async with session_factory() as db, db.begin():
                job_row = await db.get(BackgroundJob, job2_id)
                assert job_row is not None
                job_row.progress_json = {"cancel_requested": True}
                run_row = await db.get(EvalRun, run2_id)
                assert run_row is not None
                run_row.status = "cancelled"
            chunk = RetrievedChunk(
                chunk_id=uuid4(),
                document_id=doc_id,
                document_filename="Doc.pdf",
                document_date=date(2025, 2, 1),
                document_year=2025,
                doc_type="digital",
                chunk_index=0,
                primary_page=1,
                page_numbers=(1,),
                table_group_id=None,
                section_heading=None,
                content="Excerpt.",
                low_ocr_confidence=False,
                tags=(),
                semantic_distance=0.1,
                fts_score=0.4,
                rrf_score=0.03,
                final_score=0.03,
            )
            return PipelineResult(
                pipeline_mode="provena",
                content_markdown="Done.",
                citations=(),
                retrieved_chunks=(chunk,),
                confidence="high",
                cross_checked_doc_count=1,
                conflict_status="none",
                conflict_summary=None,
                abstained=False,
                provider_id="openrouter",
                model_id="mock",
                latency_ms=4,
                input_tokens=10,
                output_tokens=5,
                estimated_cost_usd=Decimal("0.000100"),
                failover_events=(),
                trace_steps=(),
            )

        class _CancelPipeline(RetrievalQAPipeline):
            mode: PipelineMode = "provena"

            def __init__(self, **kwargs: Any) -> None:
                pass

            async def run(
                self,
                query: str,  # noqa: ARG002
                context: PipelineContext,  # noqa: ARG002
                trace: TraceCollector,  # noqa: ARG002
                emit: PipelineEventEmitter | None = None,  # noqa: ARG002
            ) -> PipelineResult:
                return await _cancel_during_first()

        with patch("provena.evaluation.runner.get_pipeline_class", return_value=_CancelPipeline):
            await _drain_runner(app)

        async with session_factory() as db:
            run2 = await db.get(EvalRun, run2_id)
            job2 = await db.get(BackgroundJob, job2_id)
            assert run2 is not None
            assert run2.status == "cancelled"
            assert job2 is not None
            assert job2.status == "cancelled"
