from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING, Literal

from provena.core.normalization import fold_bengali_numerals, to_nfc
from provena.ingestion.digital_parser import ParsedTable, format_markdown_table

if TYPE_CHECKING:
    from collections.abc import Sequence

DateSource = Literal["auto", "user"]
DateTier = Literal["user_override", "content_regex", "filename_year", "pdf_metadata", "none"]

_MIN_VALID_YEAR = 1950
_MAX_VALID_YEAR = 2100
_CHROME_ZONE_LINES = 3
_MAX_CHROME_LINE_LEN = 160
_MAX_WATERMARK_LINE_LEN = 60
_CHROME_MIN_REPEAT_RATIO = 0.5
_WATERMARK_MIN_REPEAT_RATIO = 0.6
_HEADER_SIMILARITY_THRESHOLD = 0.85
_COL_SIGNATURE_AGREEMENT_THRESHOLD = 0.75

_WHITESPACE_RE = re.compile(r"\s+")
_PUNCT_STRIP_RE = re.compile(r"[^\w\s\u0980-\u09ff]+")

_PAGE_NUMBER_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"^\s*page\s+\d+(?:\s*(?:of|/)\s*\d+)?\s*$", re.IGNORECASE),
    re.compile(r"^\s*p\.?\s*\d+(?:\s*/\s*\d+)?\s*$", re.IGNORECASE),
    re.compile(r"^\s*[-–—]\s*\d+\s*[-–—]\s*$"),  # noqa: RUF001
    re.compile(r"^\s*\d+\s*/\s*\d+\s*$"),
    re.compile(r"^\s*\d+\s*$"),
    re.compile(r"^\s*পৃষ্ঠা\s*[0-9০-৯]+(?:\s*(?:/|এর)\s*[0-9০-৯]+)?\s*$"),  # noqa: RUF001
)

_KNOWN_WATERMARK_TOKENS: frozenset[str] = frozenset(
    {
        "confidential",
        "strictly confidential",
        "draft",
        "internal use only",
        "sample",
        "watermark",
        "do not distribute",
        "for internal circulation",
    }
)

_CONTINUATION_MARKER_RE = re.compile(
    r"^\s*(?:\(?\s*continued(?:\s+from\s+previous\s+page|\s+on\s+next\s+page)?\s*\)?|"
    r"contd\.?)\s*$",
    re.IGNORECASE,
)

_MONTH_MAP: dict[str, int] = {
    "jan": 1,
    "january": 1,
    "feb": 2,
    "february": 2,
    "mar": 3,
    "march": 3,
    "apr": 4,
    "april": 4,
    "may": 5,
    "jun": 6,
    "june": 6,
    "jul": 7,
    "july": 7,
    "aug": 8,
    "august": 8,
    "sep": 9,
    "sept": 9,
    "september": 9,
    "oct": 10,
    "october": 10,
    "nov": 11,
    "november": 11,
    "dec": 12,
    "december": 12,
    "জানুয়ারি": 1,
    "ফেব্রুয়ারি": 2,
    "মার্চ": 3,
    "এপ্রিল": 4,
    "মে": 5,
    "জুন": 6,
    "জুলাই": 7,
    "আগস্ট": 8,
    "সেপ্টেম্বর": 9,
    "অক্টোবর": 10,
    "নভেম্বর": 11,
    "ডিসেম্বর": 12,
}

_DATE_LABEL = (
    r"(?:effective\s+date|circular\s+date|issue\s+date|issued\s+on|dated|date|w\.e\.f\.?|"
    r"কার্যকর\s+তারিখ|তারিখ)"
)
_MONTH_ALT = "|".join(sorted(_MONTH_MAP.keys(), key=len, reverse=True))

_LABELED_ISO_RE = re.compile(
    rf"{_DATE_LABEL}\s*[:\-]?\s*(\d{{4}})[-/\.](\d{{1,2}})[-/\.](\d{{1,2}})",
    re.IGNORECASE,
)
_LABELED_DMY_RE = re.compile(
    rf"{_DATE_LABEL}\s*[:\-]?\s*(\d{{1,2}})[-/\.](\d{{1,2}})[-/\.](\d{{4}})",
    re.IGNORECASE,
)
_LABELED_D_MON_Y_RE = re.compile(
    rf"{_DATE_LABEL}\s*[:\-]?\s*(\d{{1,2}})\s+({_MONTH_ALT}),?\s+(\d{{4}})",
    re.IGNORECASE,
)
_LABELED_MON_D_Y_RE = re.compile(
    rf"{_DATE_LABEL}\s*[:\-]?\s*({_MONTH_ALT})\s+(\d{{1,2}}),?\s+(\d{{4}})",
    re.IGNORECASE,
)
_FILENAME_YEAR_RE = re.compile(r"(?<!\d)(19[5-9]\d|20\d{2}|2100)(?!\d)")
_PDF_CREATION_DATE_RE = re.compile(r"^(?:D:)?(\d{4})(\d{2})?(\d{2})?")

_PERCENT_RE = re.compile(r"^\s*[-+]?[0-9০-৯]+(?:[.,][0-9০-৯]+)?\s*%\s*$")  # noqa: RUF001
_CURRENCY_RE = re.compile(
    r"^\s*(?:[$€£৳]|bdt|usd|tk\.?|lakh|crore)\s*[-+]?[0-9০-৯,]+(?:\.[0-9০-৯]+)?\s*$",  # noqa: RUF001
    re.IGNORECASE,
)
_NUMERIC_RE = re.compile(r"^\s*[-+]?[0-9০-৯,]+(?:\.[0-9০-৯]+)?\s*$")  # noqa: RUF001
_DATE_CELL_RE = re.compile(r"^\s*(?:\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}[-/]\d{1,2}[-/]\d{2,4})\s*$")
_CODE_CELL_RE = re.compile(r"^\s*[A-Za-z0-9]+(?:[-_/][A-Za-z0-9]+)+\s*$")


@dataclass(frozen=True)
class PageCleanupInput:
    """Input page fed into artifact stripping and cross-page table stitching."""

    page_number: int
    raw_text: str
    tables: tuple[ParsedTable, ...] = ()
    extraction_mode: str = "digital"


@dataclass(frozen=True)
class CleanedPage:
    """Strictly un-stitched per-page Markdown output for Screen 4."""

    page_number: int
    markdown_content: str
    extraction_mode: str


@dataclass(frozen=True)
class StrippedArtifactsSummary:
    """Counts of chrome/watermark lines removed across a document."""

    removed_headers: int = 0
    removed_footers: int = 0
    removed_page_numbers: int = 0
    removed_watermarks: int = 0


@dataclass(frozen=True)
class TableSegmentRef:
    """Pointer back to one contributing per-page table fragment."""

    page_number: int
    table_index: int
    bbox: tuple[float, float, float, float]
    repeated_header_dropped: bool


@dataclass(frozen=True)
class StitchedTableBlock:
    """Logical multi-page table block emitted for P13 chunking (never mutates per-page MD)."""

    table_group_id: str
    primary_page: int
    page_numbers: list[int]
    headers: tuple[str, ...]
    column_count: int
    row_count: int
    markdown_content: str
    source_segments: tuple[TableSegmentRef, ...]


@dataclass(frozen=True)
class DocumentDateResult:
    """Resolved document date/year and winning precedence tier."""

    document_date: date | None
    document_year: int | None
    date_source: DateSource
    source_tier: DateTier


@dataclass(frozen=True)
class CleanupResult:
    """Combined un-stitched pages, stitched multi-page tables, and resolved date."""

    pages: tuple[CleanedPage, ...]
    stitched_tables: tuple[StitchedTableBlock, ...]
    document_date: DocumentDateResult
    artifacts_summary: StrippedArtifactsSummary


def _line_skeleton(line: str) -> str:
    """Normalize a candidate header/footer line without collapsing distinct numbered clauses."""
    collapsed = _WHITESPACE_RE.sub(" ", to_nfc(line)).strip().lower()
    # Only fold digits inside explicit page-number phrases (e.g. "page 1 of 3", "p. 2", "পৃষ্ঠা ৩")
    # so distinct numbered body lines like "Clause 1: 500" vs "Clause 2: 500" are never merged.
    collapsed = re.sub(
        r"\b(page|p\.?|পৃষ্ঠা)\s*[0-9০-৯]+(?:\s*(?:of|/|এর)\s*[0-9০-৯]+)?",  # noqa: RUF001
        r"\1 #",
        collapsed,
    )
    return re.sub(r"\b[0-9০-৯]+\s*/\s*[0-9০-৯]+\b", "#/#", collapsed)  # noqa: RUF001


def _is_table_line(line: str) -> bool:
    stripped = line.lstrip()
    return stripped.startswith("|") and "|" in stripped[1:]


def _is_page_number_line(line: str) -> bool:
    return any(pat.match(line) for pat in _PAGE_NUMBER_PATTERNS)


def _is_known_watermark(line: str) -> bool:
    norm = _WHITESPACE_RE.sub(" ", to_nfc(line)).strip().lower()
    return norm in _KNOWN_WATERMARK_TOKENS


def _collect_zone_repeats(
    pages_lines: list[list[str]],
    *,
    zone_size: int,
    min_repeat: int,
    from_top: bool,
) -> set[str]:
    counts: Counter[str] = Counter()
    for lines in pages_lines:
        non_empty = [ln for ln in lines if ln.strip()]
        zone = non_empty[:zone_size] if from_top else non_empty[-zone_size:]
        seen_on_page: set[str] = set()
        for ln in zone:
            stripped = ln.strip()
            if (
                not stripped
                or len(stripped) > _MAX_CHROME_LINE_LEN
                or _is_table_line(stripped)
                or _is_page_number_line(stripped)
            ):
                continue
            skel = _line_skeleton(stripped)
            if skel and skel not in seen_on_page:
                seen_on_page.add(skel)
                counts[skel] += 1
    return {skel for skel, cnt in counts.items() if cnt >= min_repeat}


def _collect_repeated_watermarks(
    pages_lines: list[list[str]],
    *,
    non_blank_count: int,
) -> set[str]:
    if non_blank_count < 2:  # noqa: PLR2004
        return set()
    counts: Counter[str] = Counter()
    for lines in pages_lines:
        seen_on_page: set[str] = set()
        for ln in lines:
            stripped = ln.strip()
            if not stripped or len(stripped) > _MAX_WATERMARK_LINE_LEN or _is_table_line(stripped):
                continue
            norm = _WHITESPACE_RE.sub(" ", to_nfc(stripped)).strip().lower()
            if norm and norm not in seen_on_page:
                seen_on_page.add(norm)
                counts[norm] += 1

    min_generic = max(3, math.ceil(_WATERMARK_MIN_REPEAT_RATIO * non_blank_count))
    watermarks: set[str] = set()
    for norm, cnt in counts.items():
        if (norm in _KNOWN_WATERMARK_TOKENS and cnt >= 2) or cnt >= min_generic:  # noqa: PLR2004
            watermarks.add(norm)
    return watermarks


def strip_page_artifacts(  # noqa: C901, PLR0912, PLR0915
    pages: Sequence[PageCleanupInput],
    *,
    zone_size: int = _CHROME_ZONE_LINES,
) -> tuple[list[CleanedPage], StrippedArtifactsSummary]:
    """Strip repeated headers, footers, page numbers, and diagonal watermarks cleanly."""
    if not pages:
        return [], StrippedArtifactsSummary()

    pages_lines = [to_nfc(p.raw_text).replace("\r\n", "\n").splitlines() for p in pages]
    non_blank_count = sum(1 for lines in pages_lines if any(ln.strip() for ln in lines))

    header_repeats: set[str] = set()
    footer_repeats: set[str] = set()
    if non_blank_count >= 2:  # noqa: PLR2004
        min_repeat = max(2, math.ceil(_CHROME_MIN_REPEAT_RATIO * non_blank_count))
        header_repeats = _collect_zone_repeats(
            pages_lines, zone_size=zone_size, min_repeat=min_repeat, from_top=True
        )
        footer_repeats = _collect_zone_repeats(
            pages_lines, zone_size=zone_size, min_repeat=min_repeat, from_top=False
        )
    watermark_norms = _collect_repeated_watermarks(pages_lines, non_blank_count=non_blank_count)

    removed_headers = 0
    removed_footers = 0
    removed_page_numbers = 0
    removed_watermarks = 0
    cleaned_pages: list[CleanedPage] = []

    for page_input, raw_lines in zip(pages, pages_lines, strict=True):
        non_empty_indices = [i for i, ln in enumerate(raw_lines) if ln.strip()]
        top_zone = set(non_empty_indices[:zone_size])
        bottom_zone = set(non_empty_indices[-zone_size:])

        kept: list[str] = []
        for idx, line in enumerate(raw_lines):
            stripped = line.strip()
            if not stripped:
                if kept and kept[-1] != "":
                    kept.append("")
                continue
            if _is_table_line(stripped):
                kept.append(line)
                continue

            norm = _WHITESPACE_RE.sub(" ", stripped).lower()
            in_top = idx in top_zone
            in_bottom = idx in bottom_zone

            # Known watermark tokens always count as watermarks regardless of zone.
            if norm in watermark_norms and norm in _KNOWN_WATERMARK_TOKENS:
                removed_watermarks += 1
                continue

            if (in_top or in_bottom) and _is_page_number_line(stripped):
                removed_page_numbers += 1
                continue

            skel = _line_skeleton(stripped)
            if in_top and skel in header_repeats:
                removed_headers += 1
                continue
            if in_bottom and skel in footer_repeats:
                removed_footers += 1
                continue

            if norm in watermark_norms:
                removed_watermarks += 1
                continue

            kept.append(line)

        while kept and kept[-1] == "":
            kept.pop()
        cleaned_pages.append(
            CleanedPage(
                page_number=page_input.page_number,
                markdown_content="\n".join(kept),
                extraction_mode=page_input.extraction_mode,
            )
        )

    summary = StrippedArtifactsSummary(
        removed_headers=removed_headers,
        removed_footers=removed_footers,
        removed_page_numbers=removed_page_numbers,
        removed_watermarks=removed_watermarks,
    )
    return cleaned_pages, summary


def _normalize_header_token(value: str) -> str:
    lowered = to_nfc(value).strip().lower()
    cleaned = _PUNCT_STRIP_RE.sub(" ", lowered)
    return _WHITESPACE_RE.sub(" ", cleaned).strip()


def _headers_match(prev_headers: Sequence[str], next_headers: Sequence[str]) -> bool:
    if len(prev_headers) != len(next_headers) or not prev_headers:
        return False
    norm_prev = [_normalize_header_token(h) for h in prev_headers]
    norm_next = [_normalize_header_token(h) for h in next_headers]
    if norm_prev == norm_next:
        return True
    matches = sum(1 for a, b in zip(norm_prev, norm_next, strict=True) if a == b and a != "")
    return (matches / len(norm_prev)) >= _HEADER_SIMILARITY_THRESHOLD


_CELL_SIG_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("percent", _PERCENT_RE),
    ("currency", _CURRENCY_RE),
    ("date", _DATE_CELL_RE),
    ("numeric", _NUMERIC_RE),
    ("code", _CODE_CELL_RE),
)


def _cell_type_signature(cell: str) -> str:
    stripped = cell.strip()
    if not stripped:
        return "empty"
    for label, pattern in _CELL_SIG_PATTERNS:
        if pattern.match(stripped):
            return label
    return "text"


def _is_headerless_continuation(
    prev_rows: Sequence[Sequence[str]],
    next_first_row: Sequence[str],
    column_count: int,
) -> bool:
    if not prev_rows or len(next_first_row) != column_count:
        return False
    # Dominant non-empty column type signature across previous table's data rows.
    dominant: list[str] = []
    for col_idx in range(column_count):
        sigs = [
            _cell_type_signature(row[col_idx])
            for row in prev_rows
            if col_idx < len(row) and row[col_idx].strip()
        ]
        if not sigs:
            dominant.append("empty")
        else:
            dominant.append(Counter(sigs).most_common(1)[0][0])

    comparable = 0
    agreements = 0
    has_structured_type = False
    for col_idx, expected_sig in enumerate(dominant):
        actual_sig = _cell_type_signature(next_first_row[col_idx])
        if expected_sig == "empty" or actual_sig == "empty":
            continue
        comparable += 1
        if expected_sig != "text":
            has_structured_type = True
        if actual_sig == expected_sig:
            agreements += 1

    # Require at least one structured column (numeric/percent/currency/date/code) so two
    # unrelated all-text tables do not falsely merge.
    if comparable == 0 or not has_structured_type:
        return False
    return (agreements / comparable) >= _COL_SIGNATURE_AGREEMENT_THRESHOLD


def _has_intervening_prose_after_table(cleaned_markdown: str, table: ParsedTable) -> bool:
    table_lines = [ln.strip() for ln in table.markdown.splitlines() if ln.strip()]
    if not table_lines:
        return False
    last_tbl_line = table_lines[-1]
    page_lines = [ln.strip() for ln in cleaned_markdown.splitlines() if ln.strip()]
    # Find last occurrence of the table's final row.
    idx = -1
    for pos in range(len(page_lines) - 1, -1, -1):
        if page_lines[pos] == last_tbl_line:
            idx = pos
            break
    if idx == -1:
        return False
    trailing = page_lines[idx + 1 :]
    return any(
        not _is_table_line(ln)
        and not _CONTINUATION_MARKER_RE.match(ln)
        and not _is_page_number_line(ln)
        and not _is_known_watermark(ln)
        for ln in trailing
    )


def _has_intervening_prose_before_table(cleaned_markdown: str, table: ParsedTable) -> bool:
    table_lines = [ln.strip() for ln in table.markdown.splitlines() if ln.strip()]
    if not table_lines:
        return False
    first_tbl_line = table_lines[0]
    page_lines = [ln.strip() for ln in cleaned_markdown.splitlines() if ln.strip()]
    idx = -1
    for pos, ln in enumerate(page_lines):
        if ln == first_tbl_line:
            idx = pos
            break
    if idx == -1:
        return False
    leading = page_lines[:idx]
    return any(
        not _is_table_line(ln)
        and not _CONTINUATION_MARKER_RE.match(ln)
        and not _is_page_number_line(ln)
        and not _is_known_watermark(ln)
        for ln in leading
    )


def stitch_cross_page_tables(  # noqa: C901, PLR0912, PLR0915
    pages: Sequence[PageCleanupInput],
) -> list[StitchedTableBlock]:
    """Emit multi-page stitched logical tables across strictly adjacent digital pages.

    Callers should pass already chrome-stripped page text inside ``PageCleanupInput.raw_text``
    so repeated headers/footers do not look like substantive intervening prose.
    """
    ordered = sorted(pages, key=lambda p: p.page_number)
    if len(ordered) < 2:  # noqa: PLR2004
        return []

    stitched_blocks: list[StitchedTableBlock] = []
    idx = 0
    while idx < len(ordered):
        cur_page = ordered[idx]
        if cur_page.extraction_mode != "digital" or not cur_page.tables:
            idx += 1
            continue

        anchor = cur_page.tables[-1]
        if anchor.column_count < 2:  # noqa: PLR2004
            idx += 1
            continue

        combined_rows: list[tuple[str, ...]] = list(anchor.rows)
        segments: list[TableSegmentRef] = [
            TableSegmentRef(
                page_number=anchor.page_number,
                table_index=anchor.table_index,
                bbox=anchor.bbox,
                repeated_header_dropped=False,
            )
        ]
        page_numbers: list[int] = [cur_page.page_number]
        prev_page = cur_page
        prev_table = anchor
        j = idx + 1

        while j < len(ordered):
            next_page = ordered[j]
            # Strict adjacency: never bridge across vision, skipped_blank, or missing pages.
            if (
                next_page.page_number != prev_page.page_number + 1
                or next_page.extraction_mode != "digital"
                or not next_page.tables
            ):
                break

            candidate = next_page.tables[0]
            if candidate.column_count != anchor.column_count:
                break
            if _has_intervening_prose_after_table(prev_page.raw_text, prev_table):
                break
            if _has_intervening_prose_before_table(next_page.raw_text, candidate):
                break

            repeated_header = _headers_match(anchor.headers, candidate.headers)
            if repeated_header:
                combined_rows.extend(candidate.rows)
                dropped = True
            elif _is_headerless_continuation(combined_rows, candidate.headers, anchor.column_count):
                combined_rows.append(candidate.headers)
                combined_rows.extend(candidate.rows)
                dropped = False
            else:
                break

            segments.append(
                TableSegmentRef(
                    page_number=candidate.page_number,
                    table_index=candidate.table_index,
                    bbox=candidate.bbox,
                    repeated_header_dropped=dropped,
                )
            )
            page_numbers.append(next_page.page_number)
            prev_page = next_page
            prev_table = candidate
            # Only continue chaining if the candidate is also the sole/last table on next_page.
            if len(next_page.tables) > 1:
                j += 1
                break
            j += 1

        if len(page_numbers) >= 2:  # noqa: PLR2004
            table_group_id = f"tbl_p{anchor.page_number}_t{anchor.table_index}"
            stitched_md = format_markdown_table(anchor.headers, combined_rows)
            stitched_blocks.append(
                StitchedTableBlock(
                    table_group_id=table_group_id,
                    primary_page=anchor.page_number,
                    page_numbers=page_numbers,
                    headers=anchor.headers,
                    column_count=anchor.column_count,
                    row_count=len(combined_rows),
                    markdown_content=stitched_md,
                    source_segments=tuple(segments),
                )
            )
            idx = j
        else:
            idx += 1

    return stitched_blocks


def _safe_date(year: int, month: int, day: int) -> date | None:
    if not (_MIN_VALID_YEAR <= year <= _MAX_VALID_YEAR):
        return None
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _parse_content_date(text: str) -> date | None:
    folded = fold_bengali_numerals(to_nfc(text))

    for regex_pat, order in (
        (_LABELED_ISO_RE, "ymd"),
        (_LABELED_DMY_RE, "dmy"),
    ):
        for match in regex_pat.finditer(folded):
            if order == "ymd":
                parsed = _safe_date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
            else:
                parsed = _safe_date(int(match.group(3)), int(match.group(2)), int(match.group(1)))
            if parsed is not None:
                return parsed

    for match in _LABELED_D_MON_Y_RE.finditer(folded):
        month = _MONTH_MAP.get(match.group(2).lower())
        parsed = _safe_date(int(match.group(3)), month, int(match.group(1))) if month else None
        if parsed is not None:
            return parsed

    for match in _LABELED_MON_D_Y_RE.finditer(folded):
        month = _MONTH_MAP.get(match.group(1).lower())
        parsed = _safe_date(int(match.group(3)), month, int(match.group(2))) if month else None
        if parsed is not None:
            return parsed

    return None


def _parse_filename_year(filename: str) -> int | None:
    folded = fold_bengali_numerals(to_nfc(filename))
    matches = [int(m.group(1)) for m in _FILENAME_YEAR_RE.finditer(folded)]
    valid = [y for y in matches if _MIN_VALID_YEAR <= y <= _MAX_VALID_YEAR]
    return max(valid) if valid else None


def _parse_pdf_creation_date(raw: str | None) -> tuple[date | None, int | None]:
    if not raw:
        return None, None
    match = _PDF_CREATION_DATE_RE.match(raw.strip())
    if not match:
        return None, None
    year = int(match.group(1))
    if not (_MIN_VALID_YEAR <= year <= _MAX_VALID_YEAR):
        return None, None
    month_s = match.group(2)
    day_s = match.group(3)
    if month_s and day_s:
        parsed = _safe_date(year, int(month_s), int(day_s))
        if parsed is not None:
            return parsed, year
    return None, year


def extract_document_date(  # noqa: PLR0913
    *,
    page_texts: Sequence[str],
    filename: str,
    pdf_creation_date: str | None = None,
    existing_date_source: DateSource | None = None,
    existing_document_date: date | None = None,
    existing_document_year: int | None = None,
) -> DocumentDateResult:
    """Resolve ``document_date`` / ``document_year`` with strict 4-tier precedence."""
    # Tier 1: Preserve existing user override untouched.
    if existing_date_source == "user" and (
        existing_document_date is not None or existing_document_year is not None
    ):
        resolved_year = (
            existing_document_year
            if existing_document_year is not None
            else (existing_document_date.year if existing_document_date is not None else None)
        )
        return DocumentDateResult(
            document_date=existing_document_date,
            document_year=resolved_year,
            date_source="user",
            source_tier="user_override",
        )

    # Tier 2: Circular / effective-date regex on pages 1-2.
    for text in page_texts[:2]:
        parsed = _parse_content_date(text)
        if parsed is not None:
            return DocumentDateResult(
                document_date=parsed,
                document_year=parsed.year,
                date_source="auto",
                source_tier="content_regex",
            )

    # Tier 3: Filename year pattern.
    filename_year = _parse_filename_year(filename)
    if filename_year is not None:
        return DocumentDateResult(
            document_date=None,
            document_year=filename_year,
            date_source="auto",
            source_tier="filename_year",
        )

    # Tier 4: PDF metadata CreationDate.
    meta_date, meta_year = _parse_pdf_creation_date(pdf_creation_date)
    if meta_year is not None:
        return DocumentDateResult(
            document_date=meta_date,
            document_year=meta_year,
            date_source="auto",
            source_tier="pdf_metadata",
        )

    return DocumentDateResult(
        document_date=None,
        document_year=None,
        date_source="auto",
        source_tier="none",
    )


def cleanup_document_pages(  # noqa: PLR0913
    pages: Sequence[PageCleanupInput],
    *,
    filename: str,
    pdf_creation_date: str | None = None,
    existing_date_source: DateSource | None = None,
    existing_document_date: date | None = None,
    existing_document_year: int | None = None,
) -> CleanupResult:
    """Strip chrome, stitch cross-page tables (preserving un-stitched pages), and resolve date."""
    cleaned_pages, summary = strip_page_artifacts(pages)

    # Feed chrome-stripped Markdown into the stitcher so running headers/footers never
    # masquerade as substantive intervening prose between table halves.
    stitch_inputs = [
        PageCleanupInput(
            page_number=orig.page_number,
            raw_text=cleaned.markdown_content,
            tables=orig.tables,
            extraction_mode=orig.extraction_mode,
        )
        for orig, cleaned in zip(pages, cleaned_pages, strict=True)
    ]
    stitched_tables = stitch_cross_page_tables(stitch_inputs)
    doc_date = extract_document_date(
        page_texts=[p.markdown_content for p in cleaned_pages[:2]],
        filename=filename,
        pdf_creation_date=pdf_creation_date,
        existing_date_source=existing_date_source,
        existing_document_date=existing_document_date,
        existing_document_year=existing_document_year,
    )
    return CleanupResult(
        pages=tuple(cleaned_pages),
        stitched_tables=tuple(stitched_tables),
        document_date=doc_date,
        artifacts_summary=summary,
    )
