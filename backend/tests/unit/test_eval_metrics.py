from __future__ import annotations

from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest

from provena.evaluation.metrics import (
    CaseMetricSnapshot,
    classify_result_status,
    compute_abstain_metrics,
    compute_case_deterministic_metrics,
    compute_citation_hit_rate,
    compute_run_aggregates,
    document_recall_at_k,
    extract_retrieved_sources,
    page_recall_at_k,
    sum_costs_usd,
)
from provena.retrieval.contracts import CitationRecord
from provena.retrieval.hybrid import RetrievedChunk

pytestmark = pytest.mark.unit


def _make_chunk(
    filename: str, primary_page: int, page_numbers: tuple[int, ...] | None = None
) -> RetrievedChunk:
    pages = page_numbers if page_numbers is not None else (primary_page,)
    return RetrievedChunk(
        chunk_id=uuid4(),
        document_id=uuid4(),
        document_filename=filename,
        document_date=date(2025, 2, 1),
        document_year=2025,
        doc_type="digital",
        chunk_index=0,
        primary_page=primary_page,
        page_numbers=pages,
        table_group_id=None,
        section_heading="Rates",
        content=f"Evidence from {filename} p.{primary_page}",
        low_ocr_confidence=False,
        tags=("2025",),
        semantic_distance=0.1,
        fts_score=0.5,
        rrf_score=0.03,
        final_score=0.03,
    )


def _make_citation(chunk: RetrievedChunk, *, key: str = "c1") -> CitationRecord:
    return CitationRecord(
        citation_key=key,
        document_id=chunk.document_id,
        document_filename=chunk.document_filename,
        chunk_id=chunk.chunk_id,
        primary_page=chunk.primary_page,
        page_numbers=chunk.page_numbers,
        section_heading=chunk.section_heading,
        excerpt=chunk.content,
        low_ocr_confidence=False,
        verified=True,
    )


def test_document_and_page_recall_at_k() -> None:
    expected = [
        {"filename": "SME_Loan_Policy_2023.pdf", "pages": [1]},
        {"filename": "BRPD_Circular_14_2025.pdf", "pages": [2, 3]},
    ]
    retrieved = [
        {"filename": "sme_loan_policy_2023.pdf", "pages": [1]},
        {"filename": "BRPD_Circular_14_2025.pdf", "pages": [2]},
        {"filename": "BRPD_Circular_14_2025.pdf", "pages": [3]},
    ]

    assert document_recall_at_k(expected, retrieved, k=1) == pytest.approx(0.5)
    assert document_recall_at_k(expected, retrieved, k=2) == pytest.approx(1.0)
    assert page_recall_at_k(expected, retrieved, k=2) == pytest.approx(2 / 3)
    assert page_recall_at_k(expected, retrieved) == pytest.approx(1.0)
    assert document_recall_at_k([], retrieved) is None
    assert page_recall_at_k([], retrieved) is None


def test_citation_hit_rate_checks_pool_and_expected_overlap() -> None:
    c1 = _make_chunk("SME_Loan_Policy_2023.pdf", 1)
    c2 = _make_chunk("Other_Doc.pdf", 4)
    phantom_chunk = _make_chunk("SME_Loan_Policy_2023.pdf", 1)
    expected = [{"filename": "SME_Loan_Policy_2023.pdf", "pages": [1]}]

    citations = [
        _make_citation(c1, key="c1"),
        _make_citation(c2, key="c2"),
        _make_citation(phantom_chunk, key="c3"),
    ]
    rate, pool_rate = compute_citation_hit_rate(
        citations,
        [c1, c2],
        expected,
        should_abstain=False,
    )
    assert rate == pytest.approx(1 / 3)
    assert pool_rate == pytest.approx(2 / 3)

    # Unanswerable trap: empty citations -> None; spurious citation -> 0.0
    trap_none, _ = compute_citation_hit_rate([], [], [], should_abstain=True)
    trap_spurious, _ = compute_citation_hit_rate(
        [_make_citation(c2)], [c2], [], should_abstain=True
    )
    assert trap_none is None
    assert trap_spurious == 0.0


def test_extract_retrieved_sources_merges_and_sorts_pages() -> None:
    c1 = _make_chunk("Policy.pdf", 2, (2, 1))
    c2 = _make_chunk("Policy.pdf", 3, (3,))
    assert extract_retrieved_sources([c1, c2]) == [{"filename": "Policy.pdf", "pages": [1, 2, 3]}]


def test_abstain_metrics_and_handles_none_static_fixtures() -> None:
    # TP=2, FP=1, TN=3, FN=1 -> accuracy=5/7, precision=2/3, recall=2/3
    pairs = [
        (True, True),
        (True, True),
        (True, False),
        (False, True),
        (False, False),
        (False, False),
        (False, False),
        (False, None),  # Ignored (static pre-P18 fixture convention)
    ]
    m = compute_abstain_metrics(pairs)
    assert (m.tp, m.fp, m.tn, m.fn) == (2, 1, 3, 1)
    assert m.accuracy == pytest.approx(5 / 7)
    assert m.precision == pytest.approx(2 / 3)
    assert m.recall == pytest.approx(2 / 3)


def test_cost_summation_and_strict_latency_separation() -> None:
    assert sum_costs_usd(Decimal("0.000125"), None, Decimal("0.0003754")) == Decimal("0.000500")

    rows = [
        CaseMetricSnapshot(
            status="passed",
            retrieval_recall=1.0,
            document_recall=1.0,
            page_recall=1.0,
            citation_hit_rate=1.0,
            faithfulness=0.9,
            answer_correctness=0.8,
            should_abstain=False,
            abstained=False,
            abstain_correct=True,
            inference_latency_ms=100,
            pacing_delay_ms=500,
            judge_latency_ms=300,
            estimated_cost_usd=Decimal("0.001000"),
        ),
        CaseMetricSnapshot(
            status="failed",
            retrieval_recall=0.0,
            document_recall=0.0,
            page_recall=0.0,
            citation_hit_rate=0.0,
            faithfulness=0.2,
            answer_correctness=0.0,
            should_abstain=False,
            abstained=True,
            abstain_correct=False,
            inference_latency_ms=200,
            pacing_delay_ms=700,
            judge_latency_ms=0,
            estimated_cost_usd=Decimal("0.002000"),
        ),
    ]
    agg = compute_run_aggregates(rows)
    assert agg.avg_inference_latency_ms == pytest.approx(150.0)
    assert agg.avg_pacing_delay_ms == pytest.approx(600.0)
    assert agg.avg_judge_latency_ms == pytest.approx(150.0)
    assert agg.total_cost_usd == Decimal("0.003000")
    assert agg.abstain_accuracy == pytest.approx(0.5)


def test_deterministic_metrics_and_false_abstention_status() -> None:
    c1 = _make_chunk("Doc.pdf", 2)
    det = compute_case_deterministic_metrics(
        expected_sources=[{"filename": "Doc.pdf", "pages": [2]}],
        should_abstain=False,
        retrieved_chunks=[c1],
        citations=[],
        abstained=True,
    )
    assert det.retrieval_recall == pytest.approx(1.0)
    assert det.document_recall == pytest.approx(1.0)
    assert det.page_recall == pytest.approx(1.0)
    assert det.citation_hit_rate == 0.0
    assert det.abstain_correct is False
    assert (
        classify_result_status(
            should_abstain=False,
            abstained=True,
            retrieval_recall=1.0,
            faithfulness=None,
            answer_correctness=0.0,
        )
        == "failed"
    )
