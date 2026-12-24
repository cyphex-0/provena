from __future__ import annotations

from itertools import pairwise

import pytest

from provena.ingestion.chunker import (
    ChunkerConfig,
    chunk_document,
    extract_gfm_tables_from_markdown,
    format_embedding_text,
)
from provena.ingestion.cleanup import CleanedPage, StitchedTableBlock, TableSegmentRef
from provena.ingestion.digital_parser import ParsedTable, format_markdown_table
from provena.providers.router import estimate_text_tokens_sync

pytestmark = pytest.mark.unit


def test_format_embedding_text_is_deterministic_with_and_without_heading() -> None:
    with_heading = format_embedding_text("BRPD_Circular_14_2025.pdf", "Rates > SME", "Cap is 12%")
    assert (
        with_heading == "[Document: BRPD_Circular_14_2025.pdf | Section: Rates > SME]\n\nCap is 12%"
    )
    without_heading = format_embedding_text("notes.md", None, "Plain content")
    assert without_heading == "[Document: notes.md]\n\nPlain content"
    assert (
        format_embedding_text("BRPD_Circular_14_2025.pdf", "Rates > SME", "Cap is 12%")
        == with_heading
    )


def test_chunker_config_rejects_invalid_bounds() -> None:
    with pytest.raises(ValueError, match="max_tokens"):
        ChunkerConfig(target_tokens=600, max_tokens=2048, overlap_tokens=64)
    with pytest.raises(ValueError, match="overlap_tokens"):
        ChunkerConfig(target_tokens=512, max_tokens=512, overlap_tokens=512)
    with pytest.raises(ValueError, match="target_tokens"):
        ChunkerConfig(target_tokens=600, max_tokens=512, overlap_tokens=64)


def test_chunker_tracks_heading_hierarchy_and_normalizes_bengali_and_codes() -> None:
    md = (
        "# SME Loan Policy\n\n"
        "Circular reference BRPD-14 and ERR_409_IDEMPOTENCY apply.\n\n"
        "## Eligibility Criteria\n\n"
        "বাংলাদেশ ব্যাংক সীমা ৫০ লক্ষ টাকা নির্ধারণ করেছে।"
    )
    chunks = chunk_document(
        pages=[CleanedPage(page_number=1, markdown_content=md, extraction_mode="digital")],
        filename="SME_Loan_Policy_2025.pdf",
        document_year=2025,
        tags=["sme", "2025"],
        config=ChunkerConfig(target_tokens=512, max_tokens=512, overlap_tokens=64),
    )

    assert len(chunks) >= 1
    assert all(c.document_year == 2025 for c in chunks)
    assert all(c.tags == ["sme", "2025"] for c in chunks)
    assert all(c.primary_page == 1 for c in chunks)
    assert all(c.page_numbers == [1] for c in chunks)
    assert all(c.token_count <= 512 for c in chunks)

    first_chunk = chunks[0]
    assert first_chunk.section_heading == "SME Loan Policy"
    assert "BRPD-14" in first_chunk.normalized_text
    assert "ERR_409_IDEMPOTENCY" in first_chunk.normalized_text

    last_chunk = chunks[-1]
    assert last_chunk.section_heading == "SME Loan Policy > Eligibility Criteria"
    # Bengali dual digits preserve original and folded ASCII numerals.
    assert "৫০" in last_chunk.normalized_text
    assert "50" in last_chunk.normalized_text
    assert last_chunk.embedding_text == format_embedding_text(
        "SME_Loan_Policy_2025.pdf",
        last_chunk.section_heading,
        last_chunk.content,
    )


def test_chunker_respects_token_ceiling_with_sliding_window_overlap() -> None:
    paragraphs = [
        f"Paragraph {i}: The borrower must maintain reserve ratio item-{i:02d} across quarterly "
        f"audits with documented verification under BRPD-{i}."
        for i in range(40)
    ]
    md = "# Compliance Rules\n\n" + "\n\n".join(paragraphs)
    cfg = ChunkerConfig(target_tokens=220, max_tokens=256, overlap_tokens=48)
    chunks = chunk_document(
        pages=[CleanedPage(page_number=2, markdown_content=md, extraction_mode="digital")],
        filename="Compliance.pdf",
        config=cfg,
    )

    assert len(chunks) >= 3
    for idx, chunk in enumerate(chunks):
        assert chunk.chunk_index == idx
        assert chunk.token_count <= cfg.max_tokens
        assert estimate_text_tokens_sync(chunk.embedding_text) <= cfg.max_tokens
    # Adjacent prose chunks share overlapping boundary text.
    overlap_found = False
    for prev_c, next_c in pairwise(chunks):
        prev_tail = prev_c.content.split()[-4:]
        if prev_tail and " ".join(prev_tail) in next_c.content:
            overlap_found = True
    assert overlap_found


def test_chunker_splits_oversized_table_on_row_boundaries_repeating_headers() -> None:
    headers = ("Code", "Sector", "Interest Rate", "Tenure Months", "Notes")
    rows = [
        (
            f"SEC-{i:03d}",
            f"Small Manufacturing Cluster {i}",
            f"{7.5 + (i % 5) * 0.25:.2f}%",
            str(12 + (i % 4) * 12),
            "Subsidized working capital facility subject to BRPD-14 compliance.",
        )
        for i in range(45)
    ]
    table_md = format_markdown_table(headers, rows)
    cfg = ChunkerConfig(target_tokens=300, max_tokens=320, overlap_tokens=32)

    chunks = chunk_document(
        pages=[
            CleanedPage(page_number=4, markdown_content=table_md, extraction_mode="text_direct")
        ],
        filename="rates.csv",
        config=cfg,
        default_table_group_id="tbl_csv_1",
    )

    assert len(chunks) >= 3
    expected_header = "| Code | Sector | Interest Rate | Tenure Months | Notes |"
    expected_sep = "| --- | --- | --- | --- | --- |"
    for chunk in chunks:
        assert chunk.table_group_id == "tbl_csv_1"
        assert chunk.token_count <= cfg.max_tokens
        lines = chunk.content.splitlines()
        assert lines[0] == expected_header
        assert lines[1] == expected_sep
        # Every data line must be a complete 5-column Markdown row (never split mid-row).
        for row_line in lines[2:]:
            assert row_line.startswith("| ")
            assert row_line.endswith(" |")
            assert row_line.count("|") == 6


def test_chunker_emits_stitched_cross_page_table_once_with_provenance_and_low_ocr() -> None:
    headers = ("Tier", "Limit BDT", "Rate")
    p1_table = ParsedTable(
        page_number=1,
        table_index=0,
        bbox=(10.0, 20.0, 500.0, 700.0),
        headers=headers,
        rows=(("Micro", "10 Lakh", "8.00%"), ("Small", "50 Lakh", "9.00%")),
        column_count=3,
        has_explicit_borders=True,
        empty_cell_ratio=0.0,
        markdown=format_markdown_table(
            headers,
            [("Micro", "10 Lakh", "8.00%"), ("Small", "50 Lakh", "9.00%")],
        ),
    )
    p2_table = ParsedTable(
        page_number=2,
        table_index=0,
        bbox=(10.0, 20.0, 500.0, 400.0),
        headers=headers,
        rows=(("Medium", "5 Crore", "10.50%"),),
        column_count=3,
        has_explicit_borders=True,
        empty_cell_ratio=0.0,
        markdown=format_markdown_table(headers, [("Medium", "5 Crore", "10.50%")]),
    )
    stitched_md = format_markdown_table(
        headers,
        [
            ("Micro", "10 Lakh", "8.00%"),
            ("Small", "50 Lakh", "9.00%"),
            ("Medium", "5 Crore", "10.50%"),
        ],
    )
    stitched_block = StitchedTableBlock(
        table_group_id="tbl_p1_t0",
        primary_page=1,
        page_numbers=[1, 2],
        headers=headers,
        column_count=3,
        row_count=3,
        markdown_content=stitched_md,
        source_segments=(
            TableSegmentRef(1, 0, p1_table.bbox, repeated_header_dropped=False),
            TableSegmentRef(2, 0, p2_table.bbox, repeated_header_dropped=True),
        ),
    )

    p1_md = f"# Rate Schedule\n\n{p1_table.markdown}"
    p2_md = f"{p2_table.markdown}\n\nRates remain subject to review."
    chunks = chunk_document(
        pages=[
            CleanedPage(page_number=1, markdown_content=p1_md, extraction_mode="digital"),
            CleanedPage(page_number=2, markdown_content=p2_md, extraction_mode="vision"),
        ],
        filename="Annexure_B.pdf",
        stitched_tables=[stitched_block],
        page_tables={1: (p1_table,), 2: (p2_table,)},
        page_ocr_flags={1: False, 2: True},
    )

    stitched_chunks = [c for c in chunks if c.table_group_id == "tbl_p1_t0"]
    assert len(stitched_chunks) == 1
    sc = stitched_chunks[0]
    assert sc.primary_page == 1
    assert sc.page_numbers == [1, 2]
    assert sc.low_ocr_confidence is True
    assert "Micro" in sc.content
    assert "Medium" in sc.content

    # Fragment rows from p2 must not be emitted twice outside the stitched block.
    non_table_chunks = [c for c in chunks if c.table_group_id is None]
    assert len(non_table_chunks) == 1
    assert "Rates remain subject to review." in non_table_chunks[0].content
    assert "Medium" not in non_table_chunks[0].content


def test_chunker_skips_blank_pages_and_extracts_gfm_tables_from_markdown() -> None:
    sample_md = "Intro text.\n\n| A | B |\n| --- | --- |\n| 1 | 2 |\n| 3 | 4 |\n\nOutro text."
    extracted = extract_gfm_tables_from_markdown(sample_md, page_number=3)
    assert len(extracted) == 1
    assert extracted[0].headers == ("A", "B")
    assert extracted[0].rows == (("1", "2"), ("3", "4"))

    chunks = chunk_document(
        pages=[
            CleanedPage(page_number=1, markdown_content="   ", extraction_mode="skipped_blank"),
            CleanedPage(page_number=2, markdown_content=sample_md, extraction_mode="digital"),
        ],
        filename="mixed.pdf",
    )
    assert all(c.primary_page == 2 for c in chunks)
