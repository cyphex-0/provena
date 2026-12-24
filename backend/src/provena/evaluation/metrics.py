from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import TYPE_CHECKING, Any

from provena.core.normalization import to_nfc

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from uuid import UUID

    from provena.retrieval.contracts import CitationRecord
    from provena.retrieval.hybrid import RetrievedChunk

_USD_QUANT = Decimal("0.000001")
_ZERO_USD = Decimal("0.000000")
_PASS_FAITHFULNESS_MIN = 0.8
_PASS_CORRECTNESS_MIN = 0.7
_PASS_RECALL_MIN = 0.5
_FAIL_FAITHFULNESS_MAX = 0.5
_FAIL_CORRECTNESS_MAX = 0.4


@dataclass(frozen=True)
class AbstainMetrics:
    """Binary abstention confusion matrix & metrics (positive class: should_abstain=True)."""

    accuracy: float | None
    precision: float | None
    recall: float | None
    tp: int
    fp: int
    tn: int
    fn: int


@dataclass(frozen=True)
class DeterministicCaseMetrics:
    """Zero-token deterministic retrieval, grounding, and abstention metrics for one case."""

    retrieval_recall: float | None
    document_recall: float | None
    page_recall: float | None
    citation_hit_rate: float | None
    citation_pool_grounding_rate: float | None
    abstain_correct: bool
    retrieved_sources_json: list[dict[str, Any]]


@dataclass(frozen=True)
class CaseMetricSnapshot:
    """Minimal per-row projection used for run and per-category metric aggregation."""

    status: str
    retrieval_recall: float | None
    document_recall: float | None
    page_recall: float | None
    citation_hit_rate: float | None
    faithfulness: float | None
    answer_correctness: float | None
    should_abstain: bool
    abstained: bool | None
    abstain_correct: bool | None
    inference_latency_ms: int | None
    pacing_delay_ms: int | None
    judge_latency_ms: int | None
    estimated_cost_usd: Decimal | None


@dataclass(frozen=True)
class RunAggregateMetrics:
    """Run- or category-level KPIs with strictly separated latency fields."""

    total_cases: int
    completed_cases: int
    avg_retrieval_recall: float | None
    avg_document_recall: float | None
    avg_page_recall: float | None
    avg_citation_hit_rate: float | None
    avg_faithfulness: float | None
    avg_answer_correctness: float | None
    abstain_accuracy: float | None
    abstain_precision: float | None
    abstain_recall: float | None
    avg_inference_latency_ms: float | None
    avg_pacing_delay_ms: float | None
    avg_judge_latency_ms: float | None
    total_cost_usd: Decimal


def normalize_source_filename(name: str) -> str:
    """Unicode NFC + strip + casefold normalization for robust source matching."""
    return to_nfc(name).strip().casefold()


def extract_retrieved_sources(chunks: Sequence[RetrievedChunk]) -> list[dict[str, Any]]:
    """Collapse retrieved chunks into deduplicated ``[{filename, pages}]`` preserving order."""
    ordered_keys: list[str] = []
    display_name: dict[str, str] = {}
    pages_by_key: dict[str, set[int]] = {}
    for chunk in chunks:
        key = normalize_source_filename(chunk.document_filename)
        if key not in pages_by_key:
            ordered_keys.append(key)
            display_name[key] = to_nfc(chunk.document_filename).strip()
            pages_by_key[key] = set()
        pages = [p for p in chunk.page_numbers if p >= 1]
        if not pages and chunk.primary_page >= 1:
            pages = [chunk.primary_page]
        pages_by_key[key].update(pages)
    return [
        {"filename": display_name[key], "pages": sorted(pages_by_key[key])} for key in ordered_keys
    ]


def _slice_sources(
    retrieved_sources: Sequence[Mapping[str, Any]],
    k: int | None,
) -> Sequence[Mapping[str, Any]]:
    if k is None:
        return retrieved_sources
    if k <= 0:
        return ()
    return retrieved_sources[:k]


def document_recall_at_k(
    expected_sources: Sequence[Mapping[str, Any]],
    retrieved_sources: Sequence[Mapping[str, Any]],
    *,
    k: int | None = None,
) -> float | None:
    """Fraction of unique expected filenames appearing in the top-K retrieved sources."""
    expected_docs = {
        normalize_source_filename(str(src["filename"]))
        for src in expected_sources
        if isinstance(src.get("filename"), str) and str(src["filename"]).strip()
    }
    if not expected_docs:
        return None
    retrieved_docs = {
        normalize_source_filename(str(src["filename"]))
        for src in _slice_sources(retrieved_sources, k)
        if isinstance(src.get("filename"), str) and str(src["filename"]).strip()
    }
    hits = len(expected_docs & retrieved_docs)
    return hits / len(expected_docs)


def _build_expected_targets(
    expected_sources: Sequence[Mapping[str, Any]],
) -> set[tuple[str, int | None]]:
    targets: set[tuple[str, int | None]] = set()
    for src in expected_sources:
        raw_name = src.get("filename")
        if not isinstance(raw_name, str) or not raw_name.strip():
            continue
        norm_name = normalize_source_filename(raw_name)
        valid_pages = [
            int(p)
            for p in (src.get("pages") or [])
            if not isinstance(p, bool) and isinstance(p, int) and p >= 1
        ]
        if valid_pages:
            for p in valid_pages:
                targets.add((norm_name, p))
        else:
            targets.add((norm_name, None))
    return targets


def _index_retrieved_pages(
    retrieved_sources: Sequence[Mapping[str, Any]],
    *,
    k: int | None,
) -> dict[str, set[int]]:
    indexed: dict[str, set[int]] = {}
    for src in _slice_sources(retrieved_sources, k):
        raw_name = src.get("filename")
        if not isinstance(raw_name, str) or not raw_name.strip():
            continue
        norm_name = normalize_source_filename(raw_name)
        bucket = indexed.setdefault(norm_name, set())
        for p in src.get("pages") or []:
            if not isinstance(p, bool) and isinstance(p, int) and p >= 1:
                bucket.add(p)
    return indexed


def page_recall_at_k(
    expected_sources: Sequence[Mapping[str, Any]],
    retrieved_sources: Sequence[Mapping[str, Any]],
    *,
    k: int | None = None,
) -> float | None:
    """Fraction of unique expected ``(filename, page)`` pairs covered by top-K retrieved sources.

    When an expected source omits pages (``pages: []``), falls back to document-level matching.
    """
    expected_targets = _build_expected_targets(expected_sources)
    if not expected_targets:
        return None
    retrieved_pages_by_doc = _index_retrieved_pages(retrieved_sources, k=k)
    hits = sum(
        1
        for doc_key, page_num in expected_targets
        if doc_key in retrieved_pages_by_doc
        and (page_num is None or page_num in retrieved_pages_by_doc[doc_key])
    )
    return hits / len(expected_targets)


def _expected_page_lookup(
    expected_sources: Sequence[Mapping[str, Any]],
) -> tuple[dict[str, set[int]], set[str]]:
    pages_by_doc: dict[str, set[int]] = {}
    doc_only: set[str] = set()
    for src in expected_sources:
        raw_name = src.get("filename")
        if not isinstance(raw_name, str) or not raw_name.strip():
            continue
        norm_name = normalize_source_filename(raw_name)
        raw_pages = [
            int(p)
            for p in (src.get("pages") or [])
            if not isinstance(p, bool) and isinstance(p, int) and p >= 1
        ]
        if raw_pages:
            pages_by_doc.setdefault(norm_name, set()).update(raw_pages)
        else:
            doc_only.add(norm_name)
    return pages_by_doc, doc_only


def compute_citation_hit_rate(
    citations: Sequence[CitationRecord],
    retrieved_chunks: Sequence[RetrievedChunk],
    expected_sources: Sequence[Mapping[str, Any]],
    *,
    should_abstain: bool,
) -> tuple[float | None, float | None]:
    """Return ``(expected_hit_rate, pool_grounding_rate)`` for emitted citations."""
    if should_abstain and not expected_sources:
        if not citations:
            return None, None
        # Penalize spurious citations on an unanswerable trap.
        return 0.0, 0.0

    if not citations:
        return 0.0, None

    retrieved_ids: set[UUID] = {chunk.chunk_id for chunk in retrieved_chunks}
    expected_pages_by_doc, expected_doc_only = _expected_page_lookup(expected_sources)

    pool_hits = 0
    expected_hits = 0
    for cit in citations:
        in_pool = cit.chunk_id in retrieved_ids
        if in_pool:
            pool_hits += 1
        norm_name = normalize_source_filename(cit.document_filename)
        cit_pages = {p for p in cit.page_numbers if p >= 1} or {max(1, cit.primary_page)}
        matches_expected = False
        if in_pool:
            if norm_name in expected_doc_only:
                matches_expected = True
            elif norm_name in expected_pages_by_doc:
                matches_expected = bool(cit_pages & expected_pages_by_doc[norm_name])
        if matches_expected:
            expected_hits += 1

    total = len(citations)
    expected_rate: float | None = (expected_hits / total) if expected_sources else None
    return expected_rate, pool_hits / total


def compute_case_deterministic_metrics(
    *,
    expected_sources: Sequence[Mapping[str, Any]],
    should_abstain: bool,
    retrieved_chunks: Sequence[RetrievedChunk],
    citations: Sequence[CitationRecord],
    abstained: bool,
) -> DeterministicCaseMetrics:
    """Compute all zero-token deterministic metrics for one completed eval case."""
    retrieved_sources = extract_retrieved_sources(retrieved_chunks)
    doc_recall = document_recall_at_k(expected_sources, retrieved_sources)
    pg_recall = page_recall_at_k(expected_sources, retrieved_sources)
    hit_rate, pool_rate = compute_citation_hit_rate(
        citations,
        retrieved_chunks,
        expected_sources,
        should_abstain=should_abstain,
    )
    return DeterministicCaseMetrics(
        retrieval_recall=pg_recall,
        document_recall=doc_recall,
        page_recall=pg_recall,
        citation_hit_rate=hit_rate,
        citation_pool_grounding_rate=pool_rate,
        abstain_correct=(bool(should_abstain) == bool(abstained)),
        retrieved_sources_json=retrieved_sources,
    )


def compute_abstain_metrics(pairs: Sequence[tuple[bool, bool | None]]) -> AbstainMetrics:
    """Compute abstention accuracy, precision, and recall over non-null predictions."""
    tp = fp = tn = fn = 0
    for should_abstain, actual_abstained in pairs:
        if actual_abstained is None:
            continue
        if should_abstain and actual_abstained:
            tp += 1
        elif not should_abstain and actual_abstained:
            fp += 1
        elif not should_abstain and not actual_abstained:
            tn += 1
        else:
            fn += 1

    total = tp + fp + tn + fn
    accuracy = ((tp + tn) / total) if total > 0 else None
    precision = (tp / (tp + fp)) if (tp + fp) > 0 else None
    recall = (tp / (tp + fn)) if (tp + fn) > 0 else None
    return AbstainMetrics(
        accuracy=accuracy,
        precision=precision,
        recall=recall,
        tp=tp,
        fp=fp,
        tn=tn,
        fn=fn,
    )


def sum_costs_usd(*costs: Decimal | None) -> Decimal:
    """Sum optional USD costs cleanly quantized to 6 decimal places."""
    total = sum((c for c in costs if c is not None), start=_ZERO_USD)
    return total.quantize(_USD_QUANT, rounding=ROUND_HALF_UP)


def _mean_floats(values: Sequence[float | int | None]) -> float | None:
    present = [float(v) for v in values if v is not None]
    if not present:
        return None
    return sum(present) / len(present)


def compute_run_aggregates(rows: Sequence[CaseMetricSnapshot]) -> RunAggregateMetrics:
    """Aggregate KPI scorecard with strictly separated inference, pacing, and judge latencies."""
    completed = [r for r in rows if r.status != "pending"]
    abstain = compute_abstain_metrics([(r.should_abstain, r.abstained) for r in completed])

    return RunAggregateMetrics(
        total_cases=len(rows),
        completed_cases=len(completed),
        avg_retrieval_recall=_mean_floats([r.retrieval_recall for r in completed]),
        avg_document_recall=_mean_floats([r.document_recall for r in completed]),
        avg_page_recall=_mean_floats([r.page_recall for r in completed]),
        avg_citation_hit_rate=_mean_floats([r.citation_hit_rate for r in completed]),
        avg_faithfulness=_mean_floats([r.faithfulness for r in completed]),
        avg_answer_correctness=_mean_floats([r.answer_correctness for r in completed]),
        abstain_accuracy=abstain.accuracy,
        abstain_precision=abstain.precision,
        abstain_recall=abstain.recall,
        avg_inference_latency_ms=_mean_floats([r.inference_latency_ms for r in completed]),
        avg_pacing_delay_ms=_mean_floats([r.pacing_delay_ms for r in completed]),
        avg_judge_latency_ms=_mean_floats([r.judge_latency_ms for r in completed]),
        total_cost_usd=sum_costs_usd(*(r.estimated_cost_usd for r in completed)),
    )


def classify_result_status(
    *,
    should_abstain: bool,
    abstained: bool,
    retrieval_recall: float | None,
    faithfulness: float | None,
    answer_correctness: float | None,
) -> str:
    """Classify one completed eval result row into ``passed``, ``needs_review``, or ``failed``."""
    if bool(should_abstain) != bool(abstained):
        return "failed"
    if faithfulness is not None and faithfulness < _FAIL_FAITHFULNESS_MAX:
        return "failed"
    if answer_correctness is not None and answer_correctness < _FAIL_CORRECTNESS_MAX:
        return "failed"
    if faithfulness is None or answer_correctness is None:
        return "needs_review"
    recall_ok = retrieval_recall is None or retrieval_recall >= _PASS_RECALL_MIN
    if (
        faithfulness >= _PASS_FAITHFULNESS_MIN
        and answer_correctness >= _PASS_CORRECTNESS_MIN
        and recall_ok
    ):
        return "passed"
    return "needs_review"
