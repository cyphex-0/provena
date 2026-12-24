from __future__ import annotations

import asyncio
import ctypes.util
import sys
from datetime import UTC, datetime
from uuid import uuid4

import pypdfium2  # type: ignore[import-untyped]
import pytest

from provena.core.errors import ExportPdfFallbackRequiredError
from provena.export.markdown_exporter import (
    ExportCitationData,
    ExportConversationData,
    ExportMessageData,
)
from provena.export.pdf_exporter import (
    export_conversation_pdf,
    export_html_to_pdf_bytes,
    render_export_html,
)


def _has_native_weasyprint_libs() -> bool:
    if sys.platform == "win32":
        return False
    return ctypes.util.find_library("gobject-2.0") is not None


def _bengali_conversation() -> ExportConversationData:
    return ExportConversationData(
        id=uuid4(),
        title="বাংলাদেশ ব্যাংক রিপোর্ট — Policy Summary",
        workspace_name="Demo Banking Workspace",
        exported_at=datetime(2026, 12, 25, 14, 0, tzinfo=UTC),
        messages=(
            ExportMessageData(
                id=uuid4(),
                role="assistant",
                content_markdown=(
                    "# বাংলাদেশ ব্যাংক সার্কুলার\n\n"
                    "যুক্তাক্ষর পরীক্ষা: **বাংলাদেশ ব্যাংক**, ক্ষুদ্র ও মাঝারি উদ্যোক্তা। "
                    "English mixed text with `BRPD-14` [[c1]].\n\n"
                    "| খাত | সীমা |\n| :--- | :--- |\n| SME | ৫০ লাখ টাকা |\n"
                ),
                status="complete",
                confidence="high",
                cross_checked_doc_count=2,
                conflict_status="none",
                conflict_summary=None,
                abstained=False,
                is_cached_demo=False,
                pipeline_mode="provena",
                provider_id="gemini",
                model_id="test-model",
                latency_ms=800,
                input_tokens=300,
                output_tokens=100,
                estimated_cost_usd=None,
                citations=(
                    ExportCitationData(
                        citation_key="c1",
                        document_id=uuid4(),
                        document_filename="BRPD_14_2025.pdf",
                        primary_page=1,
                        page_numbers=(1,),
                        section_heading="Policy",
                        excerpt="বাংলাদেশ ব্যাংক নির্দেশনা",
                        low_ocr_confidence=False,
                        document_year=2025,
                        extraction_modes=("vision",),
                    ),
                ),
                created_at=datetime(2026, 12, 25, 13, 59, tzinfo=UTC),
                question_prompt="বাংলাদেশ ব্যাংকের সীমা কত?",
            ),
        ),
    )


@pytest.mark.integration
async def test_pdf_export_html_and_timeout_fallback_cross_platform() -> None:
    conv = _bengali_conversation()
    html = render_export_html(conv)
    assert "বাংলাদেশ ব্যাংক" in html
    assert "যুক্তাক্ষর" in html
    assert "Noto Sans Bengali" in html

    sem = asyncio.Semaphore(1)
    with pytest.raises(ExportPdfFallbackRequiredError) as exc_info:
        await export_html_to_pdf_bytes(
            html,
            semaphore=sem,
            timeout_seconds=0.25,
            worker_module_args=("-c", "import time; time.sleep(10)"),
        )
    assert exc_info.value.status_code == 503
    assert exc_info.value.details == {"fallback_format": "markdown", "reason": "timeout"}


@pytest.mark.integration
@pytest.mark.linux_weasyprint
@pytest.mark.skipif(
    not _has_native_weasyprint_libs(),
    reason="Native Pango/HarfBuzz/Cairo libs (libgobject-2.0) unavailable on this host.",
)
async def test_live_weasyprint_renders_bengali_conjunct_pdf() -> None:
    sem = asyncio.Semaphore(1)
    pdf_bytes = await export_conversation_pdf(
        _bengali_conversation(),
        semaphore=sem,
        timeout_seconds=45.0,
    )
    assert pdf_bytes.startswith(b"%PDF-")
    assert len(pdf_bytes) > 1000
    doc = pypdfium2.PdfDocument(pdf_bytes)
    try:
        assert len(doc) >= 1
    finally:
        doc.close()
