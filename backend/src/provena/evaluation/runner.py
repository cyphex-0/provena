from __future__ import annotations

import asyncio
import time
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import structlog
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from provena.agent._structured import elapsed_ms
from provena.core.config import ModelRef
from provena.core.errors import AllProvidersRateLimitedError, ProvenaError
from provena.core.logging import redact_text, redact_value
from provena.db.models.document import Document
from provena.db.models.eval import EvalCase, EvalResult, EvalRun
from provena.db.models.workspace import Workspace
from provena.evaluation.judge import evaluate_with_judge
from provena.evaluation.metrics import (
    CaseMetricSnapshot,
    RunAggregateMetrics,
    classify_result_status,
    compute_case_deterministic_metrics,
    compute_run_aggregates,
    document_recall_at_k,
    page_recall_at_k,
    sum_costs_usd,
)
from provena.jobs.handlers import JobExecutionContext, resolve_job_owner_principal
from provena.providers.adapters.base import ProviderCallError
from provena.retrieval.contracts import ListTraceCollector, PipelineContext, PipelineMode
from provena.retrieval.hybrid import RetrievalFilters
from provena.retrieval.pipelines import get_pipeline_class

if TYPE_CHECKING:
    from uuid import UUID

    from sqlalchemy.ext.asyncio import AsyncSession

    from provena.jobs.repository import RunEvalPayload

logger = structlog.get_logger("provena.evaluation.runner")

SEARCHABLE_DOC_STATUSES: tuple[str, ...] = ("ready", "partial", "pending_vision_limit")
_RATE_LIMIT_REASONS: frozenset[str] = frozenset({"rate_limited", "quota_exhausted"})
_MAX_ERROR_SUMMARY_CHARS = 1000
_EVAL_MAX_OUTPUT_TOKENS = 1200
_EVAL_MAX_HOPS = 3


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _is_rate_limit_or_quota(exc: BaseException) -> bool:
    if isinstance(exc, AllProvidersRateLimitedError):
        return True
    return isinstance(exc, ProviderCallError) and exc.reason_code in _RATE_LIMIT_REASONS


def _is_provider_auth_failure(exc: BaseException) -> bool:
    return isinstance(exc, ProviderCallError) and exc.reason_code == "provider_auth_failed"


def _scrub_trace_snapshot(steps: tuple[Any, ...]) -> list[dict[str, Any]]:
    raw = [step.to_sse_payload() for step in steps]
    scrubbed = redact_value(raw)
    return scrubbed if isinstance(scrubbed, list) else []


def build_metric_snapshots(
    rows: list[tuple[EvalResult, EvalCase]],
) -> list[CaseMetricSnapshot]:
    """Build deterministic metric snapshots for a list of ``(EvalResult, EvalCase)`` pairs."""
    snapshots: list[CaseMetricSnapshot] = []
    for result, case in rows:
        doc_recall = document_recall_at_k(case.expected_sources_json, result.retrieved_sources_json)
        pg_recall = page_recall_at_k(case.expected_sources_json, result.retrieved_sources_json)
        snapshots.append(
            CaseMetricSnapshot(
                status=result.status,
                retrieval_recall=result.retrieval_recall,
                document_recall=doc_recall,
                page_recall=pg_recall,
                citation_hit_rate=result.citation_hit_rate,
                faithfulness=result.faithfulness,
                answer_correctness=result.answer_correctness,
                should_abstain=case.should_abstain,
                abstained=result.abstained,
                abstain_correct=result.abstain_correct,
                inference_latency_ms=result.inference_latency_ms,
                pacing_delay_ms=result.pacing_delay_ms,
                judge_latency_ms=result.judge_latency_ms,
                estimated_cost_usd=result.estimated_cost_usd,
            )
        )
    return snapshots


async def recompute_and_apply_run_aggregates(
    session: AsyncSession,
    run: EvalRun,
    *,
    now: datetime | None = None,  # noqa: ARG001 — kept for symmetry with caller timestamps
) -> RunAggregateMetrics:
    """Recompute all persisted KPI aggregates for ``run`` strictly from DB rows."""
    joined_rows = list(
        (
            await session.execute(
                select(EvalResult, EvalCase)
                .join(EvalCase, EvalCase.id == EvalResult.case_id)
                .where(EvalResult.run_id == run.id)
            )
        ).all()
    )
    snapshots = build_metric_snapshots([(res, case) for res, case in joined_rows])
    agg = compute_run_aggregates(snapshots)
    run.total_cases = agg.total_cases
    run.completed_cases = agg.completed_cases
    run.avg_retrieval_recall = agg.avg_retrieval_recall
    run.avg_faithfulness = agg.avg_faithfulness
    run.avg_answer_correctness = agg.avg_answer_correctness
    run.abstain_accuracy = agg.abstain_accuracy
    run.avg_inference_latency_ms = agg.avg_inference_latency_ms
    run.avg_pacing_delay_ms = agg.avg_pacing_delay_ms
    run.total_cost_usd = agg.total_cost_usd
    return agg


async def _ensure_pending_result_rows(
    session: AsyncSession,
    *,
    run_id: UUID,
    dataset_id: UUID,
    now: datetime,
) -> list[EvalCase]:
    cases = list(
        (
            await session.execute(
                select(EvalCase)
                .where(EvalCase.dataset_id == dataset_id)
                .order_by(EvalCase.case_code.asc(), EvalCase.id.asc())
            )
        )
        .scalars()
        .all()
    )
    for case in cases:
        stmt = (
            pg_insert(EvalResult)
            .values(
                run_id=run_id,
                case_id=case.id,
                status="pending",
                retrieved_sources_json=[],
                trace_snapshot_json=[],
                root_cause_tag="none",
                attempt_count=0,
                updated_at=now,
            )
            .on_conflict_do_nothing(constraint="uq_eval_results_run_case")
        )
        await session.execute(stmt)
    return cases


async def _mark_run_failed(
    ctx: JobExecutionContext,
    *,
    run_id: UUID,
    message: str,
    pending_result_id: UUID | None = None,
) -> None:
    safe_msg = redact_text(message)[:_MAX_ERROR_SUMMARY_CHARS]
    now = _utc_now()
    async with ctx.session_factory() as session, session.begin():
        run = await session.get(EvalRun, run_id)
        if run is None:
            return
        if pending_result_id is not None:
            res = await session.get(EvalResult, pending_result_id)
            if res is not None and res.status == "pending":
                res.attempt_count += 1
                res.updated_at = now
        agg = await recompute_and_apply_run_aggregates(session, run, now=now)
        if run.status != "cancelled":
            run.status = "failed"
            run.error_summary = safe_msg
            run.completed_at = None
    await ctx.report_progress(
        {
            "stage": "failed",
            "run_status": "failed",
            "completed_cases": agg.completed_cases,
            "total_cases": agg.total_cases,
        }
    )


async def _pause_run_for_rate_limit(
    ctx: JobExecutionContext,
    *,
    run_id: UUID,
    result_id: UUID,
    case_code: str,
    error_message: str,
) -> None:
    safe_msg = redact_text(error_message)[:_MAX_ERROR_SUMMARY_CHARS]
    now = _utc_now()
    async with ctx.session_factory() as session, session.begin():
        run = await session.get(EvalRun, run_id)
        res = await session.get(EvalResult, result_id)
        if res is not None and res.status == "pending":
            res.attempt_count += 1
            res.updated_at = now
        if run is None:
            return
        agg = await recompute_and_apply_run_aggregates(session, run, now=now)
        if run.status != "cancelled":
            run.status = "paused_rate_limit"
            run.error_summary = f"Paused on case {case_code}: {safe_msg}"[:_MAX_ERROR_SUMMARY_CHARS]
            run.completed_at = None
    await ctx.report_progress(
        {
            "stage": "paused_rate_limit",
            "run_status": "paused_rate_limit",
            "last_case_code": case_code,
            "completed_cases": agg.completed_cases,
            "total_cases": agg.total_cases,
        }
    )


async def _finalize_cancelled_and_raise(
    ctx: JobExecutionContext,
    *,
    run_id: UUID,
) -> None:
    """Commit ``eval_runs.status='cancelled'`` and raise ``CancelledError`` to sync job status."""
    now = _utc_now()
    async with ctx.session_factory() as session, session.begin():
        run = await session.get(EvalRun, run_id)
        if run is not None:
            agg = await recompute_and_apply_run_aggregates(session, run, now=now)
            run.status = "cancelled"
            run.completed_at = now
            await session.flush()
            completed, total = agg.completed_cases, agg.total_cases
        else:
            completed, total = 0, 0
    await ctx.report_progress(
        {
            "stage": "cancelled",
            "run_status": "cancelled",
            "completed_cases": completed,
            "total_cases": total,
        }
    )
    raise asyncio.CancelledError


async def _sleep_with_cancel(
    ctx: JobExecutionContext,
    *,
    delay_ms: int,
) -> tuple[int, bool]:
    """Sleep ``delay_ms`` waking immediately on ``cancel_event``.

    Returns ``(actual_elapsed_ms, was_cancelled)``.
    """
    if delay_ms <= 0:
        return 0, False
    t0 = time.perf_counter()
    try:
        await asyncio.wait_for(ctx.cancel_event.wait(), timeout=delay_ms / 1000.0)
    except TimeoutError:
        return elapsed_ms(t0), False
    return elapsed_ms(t0), True


async def _load_pending_work(
    ctx: JobExecutionContext,
    payload: RunEvalPayload,
) -> tuple[EvalRun, Workspace, list[tuple[UUID, EvalCase]]] | None:
    now = _utc_now()
    async with ctx.session_factory() as session, session.begin():
        run = await session.get(EvalRun, payload.run_id)
        if run is None or run.status in {"completed", "cancelled"}:
            return None
        ws = await session.get(Workspace, run.workspace_id)
        if ws is None:
            run.status = "failed"
            run.error_summary = "Workspace no longer exists."
            return None
        if ws.reindex_required:
            run.status = "failed"
            run.error_summary = "Workspace re-indexing is required before running evaluations."
            return None
        ready_count = int(
            (
                await session.execute(
                    select(func.count(Document.id)).where(
                        Document.workspace_id == ws.id,
                        Document.status.in_(SEARCHABLE_DOC_STATUSES),
                    )
                )
            ).scalar_one()
            or 0
        )
        if ready_count == 0:
            run.status = "failed"
            run.error_summary = "Workspace has no searchable documents."
            return None

        cases = await _ensure_pending_result_rows(
            session, run_id=run.id, dataset_id=run.dataset_id, now=now
        )
        run.status = "running"
        run.error_summary = None
        if run.started_at is None:
            run.started_at = now
        run.total_cases = len(cases)
        await session.flush()

        pending_rows = list(
            (
                await session.execute(
                    select(EvalResult.id, EvalCase)
                    .join(EvalCase, EvalCase.id == EvalResult.case_id)
                    .where(EvalResult.run_id == run.id, EvalResult.status == "pending")
                    .order_by(EvalCase.case_code.asc(), EvalCase.id.asc())
                )
            ).all()
        )
        run_snapshot = EvalRun(
            id=run.id,
            dataset_id=run.dataset_id,
            workspace_id=run.workspace_id,
            pipeline_mode=run.pipeline_mode,
            status=run.status,
            pacing_delay_ms=run.pacing_delay_ms,
            judge_provider_id=run.judge_provider_id,
            judge_model_id=run.judge_model_id,
        )
        ws_snapshot = Workspace(
            id=ws.id,
            embedding_profile_id=ws.embedding_profile_id,
            reindex_required=ws.reindex_required,
            is_demo=ws.is_demo,
        )
        return run_snapshot, ws_snapshot, [(rid, case) for rid, case in pending_rows]


async def run_eval_job(ctx: JobExecutionContext, payload: RunEvalPayload) -> None:  # noqa: C901, PLR0912, PLR0915
    """Execute a sequential, paced, per-row checkpointed evaluation run."""
    loaded = await _load_pending_work(ctx, payload)
    if loaded is None:
        return
    run_snap, ws_snap, pending_items = loaded

    principal = await resolve_job_owner_principal(
        ctx.session_factory,
        workspace_id=run_snap.workspace_id,
        fallback_user_id=payload.owner_user_id,
        fallback_session_id=payload.owner_session_id,
    )

    pipeline_mode: PipelineMode = (
        "basic_baseline" if run_snap.pipeline_mode == "basic_baseline" else "provena"
    )
    pipeline_cls: Any = get_pipeline_class(pipeline_mode)
    pipeline = pipeline_cls(
        session_factory=ctx.session_factory,
        settings=ctx.settings,
        catalog=ctx.catalog,
        model_router=ctx.model_router,
    )
    judge_override: ModelRef | None = None
    if run_snap.judge_provider_id and run_snap.judge_model_id:
        judge_override = ModelRef(
            provider_id=run_snap.judge_provider_id,
            model_id=run_snap.judge_model_id,
        )

    for idx, (result_id, case) in enumerate(pending_items):
        if await ctx.check_cancelled():
            await _finalize_cancelled_and_raise(ctx, run_id=run_snap.id)

        actual_pacing_ms = 0
        if idx > 0 and run_snap.pacing_delay_ms > 0:
            actual_pacing_ms, cancelled_during_pace = await _sleep_with_cancel(
                ctx, delay_ms=run_snap.pacing_delay_ms
            )
            if cancelled_during_pace:
                await _finalize_cancelled_and_raise(ctx, run_id=run_snap.id)

        trace = ListTraceCollector()
        pipe_ctx = PipelineContext(
            workspace_id=run_snap.workspace_id,
            principal=principal,
            filters=RetrievalFilters(),
            embedding_profile_id=ws_snap.embedding_profile_id,
            max_output_tokens=_EVAL_MAX_OUTPUT_TOKENS,
            max_hops=_EVAL_MAX_HOPS,
            is_demo=False,
        )

        # Strictly exclude pacing_delay_ms and judge_latency_ms from inference_latency_ms.
        try:
            t_inf = time.perf_counter()
            pipe_res = await pipeline.run(case.question, pipe_ctx, trace)
            inference_ms = max(elapsed_ms(t_inf), 0, int(pipe_res.latency_ms))
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 — classify rate-limit vs auth vs row error
            if _is_rate_limit_or_quota(exc):
                await _pause_run_for_rate_limit(
                    ctx,
                    run_id=run_snap.id,
                    result_id=result_id,
                    case_code=case.case_code,
                    error_message=str(exc) or "Rate limited",
                )
                return
            if _is_provider_auth_failure(exc):
                await _mark_run_failed(
                    ctx,
                    run_id=run_snap.id,
                    pending_result_id=result_id,
                    message="Provider authentication failed; check API key and resume.",
                )
                return
            err_code = exc.code.value if isinstance(exc, ProvenaError) else type(exc).__name__
            logger.warning(
                "eval_case_pipeline_error",
                run_id=str(run_snap.id),
                case_code=case.case_code,
                error_code=err_code,
            )
            now = _utc_now()
            async with ctx.session_factory() as session, session.begin():
                res = await session.get(EvalResult, result_id)
                run_row = await session.get(EvalRun, run_snap.id)
                if res is not None:
                    res.status = "error"
                    res.pacing_delay_ms = actual_pacing_ms
                    res.judge_latency_ms = 0
                    res.judge_rationale = f"Case execution error: {err_code}"
                    res.attempt_count += 1
                    res.updated_at = now
                if run_row is not None:
                    agg = await recompute_and_apply_run_aggregates(session, run_row, now=now)
                    await ctx.report_progress(
                        {
                            "stage": "running",
                            "last_case_code": case.case_code,
                            "completed_cases": agg.completed_cases,
                            "total_cases": agg.total_cases,
                        }
                    )
            if await ctx.check_cancelled():
                await _finalize_cancelled_and_raise(ctx, run_id=run_snap.id)
            continue

        det = compute_case_deterministic_metrics(
            expected_sources=case.expected_sources_json,
            should_abstain=case.should_abstain,
            retrieved_chunks=pipe_res.retrieved_chunks,
            citations=pipe_res.citations,
            abstained=pipe_res.abstained,
        )

        try:
            judge_eval = await evaluate_with_judge(
                question=case.question,
                expected_answer=case.expected_answer,
                actual_answer=pipe_res.content_markdown,
                retrieved_chunks=pipe_res.retrieved_chunks,
                should_abstain=case.should_abstain,
                abstained=pipe_res.abstained,
                citation_count=len(pipe_res.citations),
                model_router=ctx.model_router,
                judge_override=judge_override,
                principal=principal,
                workspace_id=run_snap.workspace_id,
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 — pause on rate-limit, fail on auth, else row error
            if _is_rate_limit_or_quota(exc):
                await _pause_run_for_rate_limit(
                    ctx,
                    run_id=run_snap.id,
                    result_id=result_id,
                    case_code=case.case_code,
                    error_message=f"Judge rate limited: {exc}",
                )
                return
            if _is_provider_auth_failure(exc):
                await _mark_run_failed(
                    ctx,
                    run_id=run_snap.id,
                    pending_result_id=result_id,
                    message="Judge provider authentication failed; check API key and resume.",
                )
                return
            err_code = exc.code.value if isinstance(exc, ProvenaError) else type(exc).__name__
            logger.warning(
                "eval_case_judge_error",
                run_id=str(run_snap.id),
                case_code=case.case_code,
                error_code=err_code,
            )
            judge_eval = None

        now = _utc_now()
        safe_answer = redact_text(pipe_res.content_markdown)
        safe_trace = _scrub_trace_snapshot(pipe_res.trace_steps or trace.steps)
        if judge_eval is not None:
            faithfulness = judge_eval.faithfulness
            correctness = judge_eval.answer_correctness
            judge_latency_ms = judge_eval.judge_latency_ms
            rationale = redact_text(judge_eval.judge_rationale)
            total_cost = sum_costs_usd(pipe_res.estimated_cost_usd, judge_eval.estimated_cost_usd)
        else:
            faithfulness = None
            correctness = 0.0 if (not case.should_abstain and pipe_res.abstained) else None
            judge_latency_ms = 0
            rationale = "Judge evaluation failed due to a transient provider error."
            total_cost = sum_costs_usd(pipe_res.estimated_cost_usd)

        row_status = classify_result_status(
            should_abstain=case.should_abstain,
            abstained=pipe_res.abstained,
            retrieval_recall=det.retrieval_recall,
            faithfulness=faithfulness,
            answer_correctness=correctness,
        )

        # Per-row immediate atomic commit so 429/restart never loses completed rows.
        async with ctx.session_factory() as session, session.begin():
            res = await session.get(EvalResult, result_id)
            run_row = await session.get(EvalRun, run_snap.id)
            if res is not None:
                res.status = row_status
                res.actual_answer = safe_answer
                res.abstained = pipe_res.abstained
                res.confidence = pipe_res.confidence
                res.retrieved_sources_json = det.retrieved_sources_json
                res.trace_snapshot_json = safe_trace
                res.retrieval_recall = det.retrieval_recall
                res.citation_hit_rate = det.citation_hit_rate
                res.faithfulness = faithfulness
                res.answer_correctness = correctness
                res.abstain_correct = det.abstain_correct
                res.inference_latency_ms = inference_ms
                res.pacing_delay_ms = actual_pacing_ms
                res.judge_latency_ms = judge_latency_ms
                res.estimated_cost_usd = total_cost
                res.judge_rationale = rationale
                res.attempt_count += 1
                res.updated_at = now
            if run_row is not None:
                agg = await recompute_and_apply_run_aggregates(session, run_row, now=now)
                completed_cases = agg.completed_cases
                total_cases = agg.total_cases
            else:
                completed_cases = 0
                total_cases = 0

        if await ctx.check_cancelled():
            await _finalize_cancelled_and_raise(ctx, run_id=run_snap.id)

        await ctx.report_progress(
            {
                "stage": "running",
                "last_case_code": case.case_code,
                "completed_cases": completed_cases,
                "total_cases": total_cases,
            }
        )

    now = _utc_now()
    async with ctx.session_factory() as session, session.begin():
        run_row = await session.get(EvalRun, run_snap.id)
        if run_row is None:
            return
        if run_row.status == "cancelled":
            cancelled_now = True
            await recompute_and_apply_run_aggregates(session, run_row, now=now)
        else:
            cancelled_now = False
            agg = await recompute_and_apply_run_aggregates(session, run_row, now=now)
            run_row.status = "completed"
            run_row.completed_at = now
            run_row.error_summary = None
            completed_cases = agg.completed_cases
            total_cases = agg.total_cases

    if cancelled_now:
        raise asyncio.CancelledError

    await ctx.report_progress(
        {
            "stage": "complete",
            "run_status": "completed",
            "completed_cases": completed_cases,
            "total_cases": total_cases,
        }
    )
