from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import pytest

from provena.core.logging import registered_secret
from provena.export.markdown_exporter import (
    ExportCitationData,
    ExportConversationData,
    ExportMessageData,
    build_message_export_data,
    build_safe_attachment_disposition,
    build_safe_export_filename,
    export_conversation_markdown,
    export_message_markdown,
    format_inline_citations,
    format_page_ranges,
)


def _sample_citation(**overrides: object) -> ExportCitationData:
    defaults: dict[str, object] = {
        "citation_key": "c1",
        "document_id": uuid4(),
        "document_filename": "Policy_2023.pdf",
        "primary_page": 2,
        "page_numbers": (2, 3),
        "section_heading": "SME Limits",
        "excerpt": "Maximum loan limit is 50 lakh BDT.",
        "low_ocr_confidence": False,
        "document_year": 2023,
        "extraction_modes": ("digital",),
    }
    defaults.update(overrides)
    return ExportCitationData(**defaults)  # type: ignore[arg-type]


def _sample_assistant_message(**overrides: object) -> ExportMessageData:
    defaults: dict[str, object] = {
        "id": uuid4(),
        "role": "assistant",
        "content_markdown": "The maximum SME limit is 50 lakh BDT [[c1]]. Phantom [[c99]] removed.",
        "status": "complete",
        "confidence": "high",
        "cross_checked_doc_count": 2,
        "conflict_status": "update_detected",
        "conflict_summary": {
            "summary": "2025 amendment updated limit from 30 lakh to 50 lakh BDT.",
            "items": [
                {
                    "topic": "SME loan cap",
                    "old_value": "30 lakh BDT",
                    "new_value": "50 lakh BDT",
                    "resolution": "dated_override",
                }
            ],
        },
        "abstained": False,
        "is_cached_demo": False,
        "pipeline_mode": "provena",
        "provider_id": "gemini",
        "model_id": "test-model",
        "latency_ms": 1420,
        "input_tokens": 800,
        "output_tokens": 120,
        "estimated_cost_usd": Decimal("0.001250"),
        "citations": (_sample_citation(),),
        "created_at": datetime(2026, 12, 25, 12, 0, tzinfo=UTC),
        "question_prompt": "What is the SME loan limit?",
    }
    defaults.update(overrides)
    return ExportMessageData(**defaults)  # type: ignore[arg-type]


@pytest.mark.unit
def test_format_page_ranges_collapses_contiguous_pages() -> None:
    assert format_page_ranges([]) == "—"
    assert format_page_ranges([3, 1, 2, 2, 5, 7, 8, 9]) == "1\u20133, 5, 7\u20139"
    assert format_page_ranges([4]) == "4"


@pytest.mark.unit
def test_format_inline_citations_replaces_verified_and_strips_phantom() -> None:
    cit = _sample_citation(citation_key="c1", document_filename="BRPD_14.pdf", page_numbers=(2, 3))
    rendered = format_inline_citations("Cap is 50 lakh [[c1]] and check [[c99]].", [cit])
    assert "[c1: BRPD_14.pdf, p. 2\u20133]" in rendered
    assert "[[c99]]" not in rendered
    assert "[[c1]]" not in rendered


@pytest.mark.unit
def test_export_message_markdown_includes_badges_conflict_and_bibliography() -> None:
    cit1 = _sample_citation(
        citation_key="c1",
        document_filename="Policy_2023.pdf",
        page_numbers=(1, 2),
        document_year=2023,
        extraction_modes=("digital",),
    )
    msg = _sample_assistant_message(citations=(cit1,), is_cached_demo=True)
    md = export_message_markdown(
        msg,
        workspace_name="Demo Banking",
        conversation_title="SME Limit Check",
        exported_at=datetime(2026, 12, 25, 12, 30, tzinfo=UTC),
    )

    assert "# SME Limit Check" in md
    assert "Demo Banking" in md
    assert "What is the SME loan limit?" in md
    assert "**Confidence:** High" in md
    assert "**Cross-Check:** Cross-Checked across 2 Docs" in md
    assert "**Conflict:** Update Detected" in md
    assert "2025 amendment updated limit" in md
    assert "Cached Demo" in md
    assert "[c1: Policy_2023.pdf, p. 1\u20132]" in md
    assert "[[c99]]" not in md
    assert "Latency:" in md
    assert "Tokens:" in md
    assert "$0.001250" in md
    assert "## Sources / Bibliography" in md
    assert "Policy_2023.pdf" in md
    assert "1\u20132" in md
    assert "2023" in md
    assert "digital" in md


@pytest.mark.unit
def test_export_conversation_deduplicates_bibliography_and_handles_deleted_doc() -> None:
    shared_doc_id = uuid4()
    cit_a = _sample_citation(
        citation_key="c1",
        document_id=shared_doc_id,
        document_filename="Circular.pdf",
        primary_page=1,
        page_numbers=(1,),
        document_year=2025,
        extraction_modes=("vision",),
        low_ocr_confidence=True,
    )
    cit_b = _sample_citation(
        citation_key="c2",
        document_id=shared_doc_id,
        document_filename="Circular.pdf",
        primary_page=2,
        page_numbers=(2, 3),
        document_year=2025,
        extraction_modes=("digital",),
        low_ocr_confidence=False,
    )
    cit_deleted = _sample_citation(
        citation_key="c3",
        document_id=None,
        document_filename="Removed_Doc.pdf",
        primary_page=4,
        page_numbers=(4,),
        document_year=None,
        extraction_modes=(),
        low_ocr_confidence=False,
    )
    conv = ExportConversationData(
        id=uuid4(),
        title="Multi-Turn Export",
        workspace_name="Audit WS",
        exported_at=datetime(2026, 12, 25, 13, 0, tzinfo=UTC),
        messages=(
            ExportMessageData(
                id=uuid4(),
                role="user",
                content_markdown="Compare circulars in বাংলা।",
                status="complete",
                confidence=None,
                cross_checked_doc_count=0,
                conflict_status="none",
                conflict_summary=None,
                abstained=False,
                is_cached_demo=False,
                pipeline_mode="provena",
                provider_id=None,
                model_id=None,
                latency_ms=None,
                input_tokens=0,
                output_tokens=0,
                estimated_cost_usd=None,
                citations=(),
                created_at=datetime(2026, 12, 25, 12, 50, tzinfo=UTC),
            ),
            _sample_assistant_message(
                content_markdown="See [[c1]], [[c2]], and [[c3]].",
                citations=(cit_a, cit_b, cit_deleted),
                conflict_status="unresolved_conflict",
                conflict_summary={"summary": "Two clauses disagree."},
                abstained=False,
                confidence="medium",
            ),
        ),
    )

    md = export_conversation_markdown(conv)
    assert md.count("| Circular.pdf |") == 1
    assert "1\u20133" in md
    assert "digital, vision" in md
    assert "Low OCR" in md
    assert "| Removed_Doc.pdf |" in md
    assert "unknown" in md
    assert "Unresolved Conflict" in md
    assert "বাংলা" in md


@pytest.mark.unit
def test_export_empty_conversation_renders_clean_minimal_markdown() -> None:
    conv = ExportConversationData(
        id=uuid4(),
        title="Empty Thread",
        workspace_name="Personal WS",
        exported_at=datetime(2026, 12, 25, 13, 0, tzinfo=UTC),
        messages=(),
    )
    md = export_conversation_markdown(conv)
    assert "# Empty Thread" in md
    assert "Personal WS" in md
    assert "No messages in this conversation yet." in md


@pytest.mark.unit
def test_export_markdown_scrubs_all_planted_secret_patterns() -> None:
    runtime_secret = "ultra-secret-runtime-token-987654321"  # noqa: S105
    openai_like = "sk-proj1234567890abcdefghijklmnop"
    openrouter_like = "sk-or-v1-1234567890abcdefghijklmnop"
    anthropic_like = "sk-ant-api03-1234567890abcdefghijklmnop"
    gemini_like = "AIzaSyA1234567890abcdefghijklmnop"
    groq_like = "gsk_1234567890abcdefghijklmnop"
    jina_like = "jina_1234567890abcdefghijklmnop"
    cf_like = "cfut_1234567890abcdefghijklmnop"
    dsn = "postgresql+asyncpg://user:supersecretpw@db.example.com/provena"
    bearer = "Bearer eyJhbGciOiJIUzI1NiJ9.abcdef"

    with registered_secret(runtime_secret):
        msg = _sample_assistant_message(
            content_markdown=(
                f"Leaks: {runtime_secret} {openai_like} {openrouter_like} "
                f"{anthropic_like} {gemini_like} {groq_like} {jina_like} {cf_like}"
            ),
            question_prompt=f"Prompt leak {dsn} and {bearer}",
            conflict_summary={"summary": f"Conflict leak {runtime_secret}"},
            citations=(
                _sample_citation(
                    document_filename=f"doc_{gemini_like}.pdf",
                    excerpt=f"Excerpt leak {openrouter_like}",
                ),
            ),
        )
        data = build_message_export_data(
            msg,
            workspace_name="Secret Test WS",
            conversation_title=f"Title {runtime_secret}",
        )
        md = export_conversation_markdown(data)

    for leaked in (
        runtime_secret,
        openai_like,
        openrouter_like,
        anthropic_like,
        gemini_like,
        groq_like,
        jina_like,
        cf_like,
        "supersecretpw",
        "eyJhbGciOiJIUzI1NiJ9.abcdef",
    ):
        assert leaked not in md
    assert "[REDACTED]" in md


@pytest.mark.unit
def test_build_safe_export_filename_and_disposition_with_bengali() -> None:
    fname = build_safe_export_filename('বাংলাদেশ "ব্যাংক";\r\nReport', suffix="answer", ext="pdf")
    assert '"' not in fname
    assert "\r" not in fname
    assert "\n" not in fname
    assert ";" not in fname
    assert fname.endswith(".pdf")

    header = build_safe_attachment_disposition(fname)
    assert header.startswith("attachment; filename=")
    assert "filename*=UTF-8''" in header
    assert "\r" not in header
    assert "\n" not in header
