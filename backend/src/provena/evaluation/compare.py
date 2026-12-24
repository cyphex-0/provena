from __future__ import annotations

from typing import TYPE_CHECKING, Any

from sqlalchemy import select

from provena.core.errors import ProvenaValidationError
from provena.db.models.eval import EVAL_CATEGORIES, EvalCase, EvalResult
from provena.evaluation.dataset_service import get_run_for_read
from provena.evaluation.metrics import RunAggregateMetrics, compute_run_aggregates
from provena.evaluation.runner import build_metric_snapshots

if TYPE_CHECKING:
    from decimal import Decimal
    from uuid import UUID

    from sqlalchemy.ext.asyncio import AsyncSession

    from provena.auth.service import Principal
    from provena.db.models.eval import EvalRun


def _delta_float(candidate: float | None, baseline: float | None) -> float | None:
    if candidate is None or baseline is None:
        return None
    return round(candidate - baseline, 6)


def _delta_cost(candidate: Decimal, baseline: Decimal) -> float:
    return round(float(candidate - baseline), 6)


def _serialize_metrics(agg: RunAggregateMetrics) -> dict[str, Any]:
    return {
        "total_cases": agg.total_cases,
        "completed_cases": agg.completed_cases,
        "retrieval_recall": agg.avg_retrieval_recall,
        "document_recall": agg.avg_document_recall,
        "page_recall": agg.avg_page_recall,
        "citation_hit_rate": agg.avg_citation_hit_rate,
        "faithfulness": agg.avg_faithfulness,
        "answer_correctness": agg.avg_answer_correctness,
        "abstain_accuracy": agg.abstain_accuracy,
        "abstain_precision": agg.abstain_precision,
        "abstain_recall": agg.abstain_recall,
        "avg_inference_latency_ms": agg.avg_inference_latency_ms,
        "avg_pacing_delay_ms": agg.avg_pacing_delay_ms,
        "avg_judge_latency_ms": agg.avg_judge_latency_ms,
        "total_cost_usd": float(agg.total_cost_usd),
    }


def _serialize_run_side(run: EvalRun, agg: RunAggregateMetrics) -> dict[str, Any]:
    data = _serialize_metrics(agg)
    data.update(
        {
            "id": str(run.id),
            "dataset_id": str(run.dataset_id),
            "pipeline_mode": run.pipeline_mode,
            "status": run.status,
            "avg_retrieval_recall": agg.avg_retrieval_recall,
            "avg_faithfulness": agg.avg_faithfulness,
            "avg_answer_correctness": agg.avg_answer_correctness,
            "started_at": run.started_at.isoformat() if run.started_at else None,
            "completed_at": run.completed_at.isoformat() if run.completed_at else None,
        }
    )
    return data


def _serialize_deltas(
    baseline: RunAggregateMetrics,
    candidate: RunAggregateMetrics,
) -> dict[str, Any]:
    return {
        "retrieval_recall": _delta_float(
            candidate.avg_retrieval_recall, baseline.avg_retrieval_recall
        ),
        "faithfulness": _delta_float(candidate.avg_faithfulness, baseline.avg_faithfulness),
        "answer_correctness": _delta_float(
            candidate.avg_answer_correctness, baseline.avg_answer_correctness
        ),
        "abstain_accuracy": _delta_float(candidate.abstain_accuracy, baseline.abstain_accuracy),
        "avg_inference_latency_ms": _delta_float(
            candidate.avg_inference_latency_ms, baseline.avg_inference_latency_ms
        ),
        "total_cost_usd": _delta_cost(candidate.total_cost_usd, baseline.total_cost_usd),
    }


async def _load_run_rows(
    session: AsyncSession,
    run_id: UUID,
) -> list[tuple[EvalResult, EvalCase]]:
    return list(
        (
            await session.execute(
                select(EvalResult, EvalCase)
                .join(EvalCase, EvalCase.id == EvalResult.case_id)
                .where(EvalResult.run_id == run_id)
                .order_by(EvalCase.case_code.asc(), EvalCase.id.asc())
            )
        ).all()
    )


async def compare_eval_runs(
    session: AsyncSession,
    *,
    baseline_run_id: UUID,
    candidate_run_id: UUID,
    principal: Principal,
) -> dict[str, Any]:
    """Compute side-by-side deltas across all 5 KPIs and all 4 categories on the same dataset."""
    base_run, _base_ds, _base_ws = await get_run_for_read(baseline_run_id, principal, session)
    cand_run, _cand_ds, _cand_ws = await get_run_for_read(candidate_run_id, principal, session)

    if base_run.dataset_id != cand_run.dataset_id:
        msg = "Runs must belong to the same dataset for A/B comparison."
        raise ProvenaValidationError(msg)

    base_rows = await _load_run_rows(session, base_run.id)
    cand_rows = await _load_run_rows(session, cand_run.id)

    base_agg = compute_run_aggregates(build_metric_snapshots(base_rows))
    cand_agg = compute_run_aggregates(build_metric_snapshots(cand_rows))

    base_by_cat: dict[str, list[tuple[EvalResult, EvalCase]]] = {cat: [] for cat in EVAL_CATEGORIES}
    cand_by_cat: dict[str, list[tuple[EvalResult, EvalCase]]] = {cat: [] for cat in EVAL_CATEGORIES}
    for pair in base_rows:
        cat = pair[1].category
        base_by_cat.setdefault(cat, []).append(pair)
    for pair in cand_rows:
        cat = pair[1].category
        cand_by_cat.setdefault(cat, []).append(pair)

    by_category: dict[str, Any] = {}
    for cat in EVAL_CATEGORIES:
        b_cat_rows = base_by_cat.get(cat, [])
        c_cat_rows = cand_by_cat.get(cat, [])
        b_cat_agg = compute_run_aggregates(build_metric_snapshots(b_cat_rows))
        c_cat_agg = compute_run_aggregates(build_metric_snapshots(c_cat_rows))
        by_category[cat] = {
            "case_count": max(len(b_cat_rows), len(c_cat_rows)),
            "baseline": _serialize_metrics(b_cat_agg),
            "candidate": _serialize_metrics(c_cat_agg),
            "deltas": _serialize_deltas(b_cat_agg, c_cat_agg),
        }

    return {
        "baseline": _serialize_run_side(base_run, base_agg),
        "candidate": _serialize_run_side(cand_run, cand_agg),
        "deltas": _serialize_deltas(base_agg, cand_agg),
        "by_category": by_category,
    }
