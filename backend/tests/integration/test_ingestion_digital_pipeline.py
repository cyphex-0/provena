from __future__ import annotations

import asyncio
from datetime import date
from typing import TYPE_CHECKING

import pytest

from provena.ingestion.cleanup import PageCleanupInput, cleanup_document_pages
from provena.ingestion.digital_parser import parse_digital_pdf_pages
from provena.ingestion.pdf_worker import inspect_pdf_batched, probe_pdf_async
from provena.ingestion.triage import classify_document_type, triage_pages
from tests.unit._pdf_factory import (
    ImageSpec,
    PageSpec,
    TableSpec,
    TextLineSpec,
    build_synthetic_pdf,
)

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.integration


@pytest.mark.asyncio
async def test_mixed_5_page_digital_ingestion_end_to_end(tmp_path: Path) -> None:
    """Exercise pdf_worker (subprocess) -> triage -> digital_parser -> cleanup."""
    pdf_path = tmp_path / "BRPD_Policy_2023.pdf"
    pdf_path.write_bytes(
        build_synthetic_pdf(
            [
                # p.1: digital + running chrome + effective date + table half 1
                PageSpec(
                    lines=(
                        TextLineSpec(x=50, y=760, text="Bangladesh Bank Policy"),
                        TextLineSpec(x=50, y=730, text="Effective Date: 15 March 2025"),
                        TextLineSpec(x=50, y=40, text="Page 1 of 5"),
                        TextLineSpec(x=50, y=22, text="Official Footer"),
                    ),
                    tables=(
                        TableSpec(
                            x=50,
                            top_y=690,
                            col_widths=(170, 110, 110),
                            row_height=24,
                            rows=(
                                ("Category", "Min Rate", "Max Rate"),
                                ("SME Micro", "8.0%", "10.0%"),
                                ("SME Small", "9.0%", "11.0%"),
                            ),
                        ),
                    ),
                ),
                # p.2: digital + running chrome + table half 2 (repeated header)
                PageSpec(
                    lines=(
                        TextLineSpec(x=50, y=760, text="Bangladesh Bank Policy"),
                        TextLineSpec(x=50, y=40, text="Page 2 of 5"),
                        TextLineSpec(x=50, y=22, text="Official Footer"),
                    ),
                    tables=(
                        TableSpec(
                            x=50,
                            top_y=690,
                            col_widths=(170, 110, 110),
                            row_height=24,
                            rows=(
                                ("Category", "Min Rate", "Max Rate"),
                                ("SME Medium", "9.5%", "12.0%"),
                                ("Women Owned", "5.0%", "7.0%"),
                            ),
                        ),
                    ),
                ),
                # p.3: blank page
                PageSpec(),
                # p.4: Bijoy SutonnyMJ page -> must bypass digital extraction
                PageSpec(
                    custom_fonts={"FB": "SutonnyMJ"},
                    lines=(
                        TextLineSpec(
                            x=50,
                            y=700,
                            text="evsjv‡`k e¨vsK mvKz©jvi bs 14",
                            font_key="FB",
                        ),
                    ),
                ),
                # p.5: scanned image page -> must route to vision
                PageSpec(images=(ImageSpec(x=0, y=0, width=612, height=792),)),
            ],
            creation_date="D:20220110000000",
        )
    )
    sem = asyncio.Semaphore(1)

    probe = await probe_pdf_async(
        pdf_path, semaphore=sem, isolation_mode="subprocess", max_total_pages=200
    )
    assert probe.page_count == 5

    inspections = await inspect_pdf_batched(
        pdf_path, semaphore=sem, batch_size=2, isolation_mode="subprocess", max_total_pages=200
    )
    triaged = triage_pages(inspections)
    assert [t.extraction_mode for t in triaged] == [
        "digital",
        "digital",
        "skipped_blank",
        "vision",
        "vision",
    ]
    assert triaged[2].triage_reason == "blank"
    assert triaged[3].triage_reason == "bijoy_broken_cmap"
    assert triaged[4].triage_reason == "scanned_image"
    assert classify_document_type(triaged) == "mixed"

    digital_nums = [t.page_number for t in triaged if t.extraction_mode == "digital"]
    assert digital_nums == [1, 2]
    parsed = await parse_digital_pdf_pages(
        pdf_path, pages=digital_nums, semaphore=sem, isolation_mode="subprocess"
    )
    parsed_by_num = {p.page_number: p for p in parsed}

    cleanup_inputs = [
        PageCleanupInput(
            page_number=t.page_number,
            raw_text=(
                parsed_by_num[t.page_number].markdown_content
                if t.page_number in parsed_by_num
                else ""
            ),
            tables=(parsed_by_num[t.page_number].tables if t.page_number in parsed_by_num else ()),
            extraction_mode=t.extraction_mode,
        )
        for t in triaged
    ]
    cleaned = cleanup_document_pages(
        cleanup_inputs,
        filename="BRPD_Policy_2023.pdf",
        pdf_creation_date=probe.metadata.get("creation_date"),
    )

    # Un-stitched per-page Markdown preserved for Screen 4.
    assert "SME Micro" in cleaned.pages[0].markdown_content
    assert "SME Medium" not in cleaned.pages[0].markdown_content
    assert "SME Medium" in cleaned.pages[1].markdown_content
    assert "SME Micro" not in cleaned.pages[1].markdown_content
    assert "Bangladesh Bank Policy" not in cleaned.pages[0].markdown_content
    assert "Official Footer" not in cleaned.pages[1].markdown_content

    # Stitched block emitted for P13 chunker.
    assert len(cleaned.stitched_tables) == 1
    stitched = cleaned.stitched_tables[0]
    assert stitched.table_group_id == "tbl_p1_t0"
    assert stitched.primary_page == 1
    assert stitched.page_numbers == [1, 2]
    assert stitched.row_count == 4

    # Date precedence picks Tier 2 (content regex) over filename (2023) and metadata (2022).
    assert cleaned.document_date.document_date == date(2025, 3, 15)
    assert cleaned.document_date.document_year == 2025
    assert cleaned.document_date.date_source == "auto"
    assert cleaned.document_date.source_tier == "content_regex"
