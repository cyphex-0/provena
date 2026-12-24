from __future__ import annotations

from datetime import date

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from provena.ingestion.cleanup import (
    PageCleanupInput,
    cleanup_document_pages,
    extract_document_date,
    stitch_cross_page_tables,
    strip_page_artifacts,
)
from provena.ingestion.digital_parser import ParsedTable

pytestmark = pytest.mark.unit


class TestStripPageArtifacts:
    def test_strips_repeated_headers_footers_page_numbers_and_watermarks(self) -> None:
        pages = [
            PageCleanupInput(
                page_number=1,
                raw_text=(
                    "Bangladesh Bank — Confidential\n"
                    "CONFIDENTIAL\n"
                    "Unique body alpha on page one.\n"
                    "Page 1 of 3\n"
                    "Dhaka Head Office Footer"
                ),
            ),
            PageCleanupInput(
                page_number=2,
                raw_text=(
                    "Bangladesh Bank — Confidential\n"
                    "CONFIDENTIAL\n"
                    "Unique body beta on page two.\n"
                    "Page 2 of 3\n"
                    "Dhaka Head Office Footer"
                ),
            ),
            PageCleanupInput(
                page_number=3,
                raw_text=(
                    "Bangladesh Bank — Confidential\n"
                    "CONFIDENTIAL\n"
                    "Unique body gamma on page three.\n"
                    "পৃষ্ঠা ৩/৩\n"
                    "Dhaka Head Office Footer"
                ),
            ),
        ]
        cleaned, summary = strip_page_artifacts(pages)
        assert cleaned[0].markdown_content == "Unique body alpha on page one."
        assert cleaned[1].markdown_content == "Unique body beta on page two."
        assert cleaned[2].markdown_content == "Unique body gamma on page three."
        assert summary.removed_headers >= 3
        assert summary.removed_footers >= 3
        assert summary.removed_watermarks >= 3
        assert summary.removed_page_numbers >= 3

    @settings(max_examples=60, deadline=None)
    @given(
        n_pages=st.integers(min_value=2, max_value=6),
        data=st.data(),
    )
    def test_unique_body_lines_survive_and_cleanup_is_idempotent(
        self, n_pages: int, data: st.DataObject
    ) -> None:
        body_by_page: list[list[str]] = []
        pages: list[PageCleanupInput] = []
        for idx in range(1, n_pages + 1):
            lines = [
                f"BODY-{idx}-{j}-"
                + data.draw(st.text(alphabet="abcdefghij0123456789 ", min_size=5, max_size=24))
                for j in range(3)
            ]
            body_by_page.append(lines)
            raw = "\n".join(
                [
                    "ACME BANK INTERNAL HEADER",
                    *lines,
                    f"Page {idx} of {n_pages}",
                    "Registered Office Footer",
                ]
            )
            pages.append(PageCleanupInput(page_number=idx, raw_text=raw))

        once, _ = strip_page_artifacts(pages)
        for idx, cleaned in enumerate(once):
            for expected in body_by_page[idx]:
                assert expected.strip() in cleaned.markdown_content

        # Idempotence invariant: running cleanup twice yields identical output.
        re_inputs = [
            PageCleanupInput(page_number=p.page_number, raw_text=p.markdown_content) for p in once
        ]
        twice, _ = strip_page_artifacts(re_inputs)
        assert [p.markdown_content for p in twice] == [p.markdown_content for p in once]


class TestCrossPageTableStitcher:
    def test_stitches_repeated_header_table_while_keeping_pages_unstitched(self) -> None:
        t1 = ParsedTable(
            page_number=1,
            table_index=0,
            bbox=(50.0, 100.0, 500.0, 300.0),
            headers=("Segment", "Min Rate", "Max Rate"),
            rows=(("Micro", "8%", "10%"), ("Small", "9%", "11%")),
            column_count=3,
            has_explicit_borders=True,
            empty_cell_ratio=0.0,
            markdown=(
                "| Segment | Min Rate | Max Rate |\n"
                "| --- | --- | --- |\n"
                "| Micro | 8% | 10% |\n"
                "| Small | 9% | 11% |"
            ),
        )
        t2 = ParsedTable(
            page_number=2,
            table_index=0,
            bbox=(50.0, 60.0, 500.0, 260.0),
            headers=("Segment", "Min Rate", "Max Rate"),
            rows=(("Medium", "9.5%", "12%"), ("Women", "5%", "7%")),
            column_count=3,
            has_explicit_borders=True,
            empty_cell_ratio=0.0,
            markdown=(
                "| Segment | Min Rate | Max Rate |\n"
                "| --- | --- | --- |\n"
                "| Medium | 9.5% | 12% |\n"
                "| Women | 5% | 7% |"
            ),
        )
        # Running header/footer sit between the two halves and must NOT block stitching.
        raw_pages = [
            PageCleanupInput(
                page_number=1,
                raw_text=f"Running Header\n{t1.markdown}\nPage 1 of 2\nRunning Footer",
                tables=(t1,),
                extraction_mode="digital",
            ),
            PageCleanupInput(
                page_number=2,
                raw_text=f"Running Header\n{t2.markdown}\nPage 2 of 2\nRunning Footer",
                tables=(t2,),
                extraction_mode="digital",
            ),
        ]
        result = cleanup_document_pages(raw_pages, filename="rates.pdf")

        # Per-page markdown MUST stay strictly un-stitched for Screen 4!
        assert "Micro" in result.pages[0].markdown_content
        assert "Medium" not in result.pages[0].markdown_content
        assert "Medium" in result.pages[1].markdown_content
        assert "Micro" not in result.pages[1].markdown_content

        assert len(result.stitched_tables) == 1
        stitched = result.stitched_tables[0]
        assert stitched.table_group_id == "tbl_p1_t0"
        assert stitched.primary_page == 1
        assert stitched.page_numbers == [1, 2]
        assert stitched.row_count == 4
        assert stitched.markdown_content.count("| Segment | Min Rate | Max Rate |") == 1
        assert "Micro" in stitched.markdown_content
        assert "Women" in stitched.markdown_content
        assert stitched.source_segments[1].repeated_header_dropped is True

    def test_stitches_headerless_numeric_continuation_and_3_page_chain(self) -> None:
        t1 = ParsedTable(
            page_number=1,
            table_index=0,
            bbox=(0, 0, 100, 100),
            headers=("Code", "Rate"),
            rows=(("BRPD-1", "9.0%"),),
            column_count=2,
            has_explicit_borders=True,
            empty_cell_ratio=0.0,
            markdown="| Code | Rate |\n| --- | --- |\n| BRPD-1 | 9.0% |",
        )
        t2 = ParsedTable(
            page_number=2,
            table_index=0,
            bbox=(0, 0, 100, 100),
            headers=("BRPD-2", "9.5%"),
            rows=(("BRPD-3", "10.0%"),),
            column_count=2,
            has_explicit_borders=True,
            empty_cell_ratio=0.0,
            markdown="| BRPD-2 | 9.5% |\n| --- | --- |\n| BRPD-3 | 10.0% |",
        )
        t3 = ParsedTable(
            page_number=3,
            table_index=0,
            bbox=(0, 0, 100, 100),
            headers=("Code", "Rate"),
            rows=(("BRPD-4", "10.5%"),),
            column_count=2,
            has_explicit_borders=True,
            empty_cell_ratio=0.0,
            markdown="| Code | Rate |\n| --- | --- |\n| BRPD-4 | 10.5% |",
        )
        cleaned = [
            PageCleanupInput(page_number=1, raw_text=t1.markdown, tables=(t1,)),
            PageCleanupInput(page_number=2, raw_text=t2.markdown, tables=(t2,)),
            PageCleanupInput(page_number=3, raw_text=t3.markdown, tables=(t3,)),
        ]
        stitched = stitch_cross_page_tables(cleaned)
        assert len(stitched) == 1
        assert stitched[0].page_numbers == [1, 2, 3]
        assert stitched[0].row_count == 4
        assert stitched[0].table_group_id == "tbl_p1_t0"
        assert stitched[0].source_segments[1].repeated_header_dropped is False
        assert stitched[0].source_segments[2].repeated_header_dropped is True

    def test_does_not_stitch_across_gap_prose_or_mismatched_columns(self) -> None:
        t1 = ParsedTable(
            page_number=1,
            table_index=0,
            bbox=(0, 0, 100, 100),
            headers=("A", "B"),
            rows=(("1", "2"),),
            column_count=2,
            has_explicit_borders=True,
            empty_cell_ratio=0.0,
            markdown="| A | B |\n| --- | --- |\n| 1 | 2 |",
        )
        t2_vision_gap = ParsedTable(
            page_number=3,
            table_index=0,
            bbox=(0, 0, 100, 100),
            headers=("A", "B"),
            rows=(("3", "4"),),
            column_count=2,
            has_explicit_borders=True,
            empty_cell_ratio=0.0,
            markdown="| A | B |\n| --- | --- |\n| 3 | 4 |",
        )
        # Non-adjacent page_number (page 2 was vision/skipped_blank) must NOT bridge.
        pages_gap = [
            PageCleanupInput(page_number=1, raw_text=t1.markdown, tables=(t1,)),
            PageCleanupInput(page_number=2, raw_text="", tables=(), extraction_mode="vision"),
            PageCleanupInput(
                page_number=3, raw_text=t2_vision_gap.markdown, tables=(t2_vision_gap,)
            ),
        ]
        assert stitch_cross_page_tables(pages_gap) == []

        # Substantive prose between tables must block stitching.
        t2_adj = ParsedTable(
            page_number=2,
            table_index=0,
            bbox=(0, 0, 100, 100),
            headers=("A", "B"),
            rows=(("3", "4"),),
            column_count=2,
            has_explicit_borders=True,
            empty_cell_ratio=0.0,
            markdown="| A | B |\n| --- | --- |\n| 3 | 4 |",
        )
        pages_prose = [
            PageCleanupInput(
                page_number=1,
                raw_text=f"{t1.markdown}\nThis substantive paragraph ends the section completely.",
                tables=(t1,),
            ),
            PageCleanupInput(page_number=2, raw_text=t2_adj.markdown, tables=(t2_adj,)),
        ]
        assert stitch_cross_page_tables(pages_prose) == []

        # Different column count must NOT stitch.
        t2_cols = ParsedTable(
            page_number=2,
            table_index=0,
            bbox=(0, 0, 100, 100),
            headers=("A", "B", "C"),
            rows=(("3", "4", "5"),),
            column_count=3,
            has_explicit_borders=True,
            empty_cell_ratio=0.0,
            markdown="| A | B | C |\n| --- | --- | --- |\n| 3 | 4 | 5 |",
        )
        pages_cols = [
            PageCleanupInput(page_number=1, raw_text=t1.markdown, tables=(t1,)),
            PageCleanupInput(page_number=2, raw_text=t2_cols.markdown, tables=(t2_cols,)),
        ]
        assert stitch_cross_page_tables(pages_cols) == []


class TestDocumentDatePrecedence:
    def test_all_four_tiers_strict_precedence(self) -> None:
        # Tier 1: existing user override beats everything.
        r1 = extract_document_date(
            page_texts=("Effective Date: 15 March 2025",),
            filename="Policy_2024.pdf",
            pdf_creation_date="D:20220101000000",
            existing_date_source="user",
            existing_document_date=date(2021, 5, 10),
            existing_document_year=2021,
        )
        assert (r1.document_date, r1.document_year, r1.date_source, r1.source_tier) == (
            date(2021, 5, 10),
            2021,
            "user",
            "user_override",
        )

        # Tier 2: p.1-2 circular/effective-date regex beats filename year and PDF metadata.
        r2 = extract_document_date(
            page_texts=("BRPD Circular No. 14\nEffective Date: 15 March 2025",),
            filename="Policy_2023.pdf",
            pdf_creation_date="D:20220101000000",
        )
        assert (r2.document_date, r2.document_year, r2.date_source, r2.source_tier) == (
            date(2025, 3, 15),
            2025,
            "auto",
            "content_regex",
        )

        # Tier 2 also accepts Bengali digits (তারিখ: ১৫/০৩/২০২৫).
        r2_bn = extract_document_date(
            page_texts=("তারিখ: ১৫/০৩/২০২৫",),
            filename="notice.pdf",
            pdf_creation_date="D:20220101000000",
        )
        assert (r2_bn.document_date, r2_bn.document_year, r2_bn.source_tier) == (
            date(2025, 3, 15),
            2025,
            "content_regex",
        )

        # Tier 3: filename year beats PDF metadata (ignores invalid date 31/02/2025).
        r3 = extract_document_date(
            page_texts=("Date: 31/02/2025",),
            filename="SME_Loan_Policy_2023_12345678.pdf",
            pdf_creation_date="D:20220615000000",
        )
        assert (r3.document_date, r3.document_year, r3.date_source, r3.source_tier) == (
            None,
            2023,
            "auto",
            "filename_year",
        )

        # Tier 4: PDF CreationDate fallback.
        r4 = extract_document_date(
            page_texts=("General memo without explicit date.",),
            filename="appendix.pdf",
            pdf_creation_date="D:20220615143000+06'00'",
        )
        assert (r4.document_date, r4.document_year, r4.date_source, r4.source_tier) == (
            date(2022, 6, 15),
            2022,
            "auto",
            "pdf_metadata",
        )

        # None when no tier matches.
        r5 = extract_document_date(page_texts=("No date here",), filename="memo.pdf")
        assert (r5.document_date, r5.document_year, r5.date_source, r5.source_tier) == (
            None,
            None,
            "auto",
            "none",
        )
