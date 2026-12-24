from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

from provena.core.normalization import normalize_for_search, to_nfc
from provena.ingestion.digital_parser import ParsedTable
from provena.providers.router import estimate_text_tokens_sync

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from provena.ingestion.cleanup import CleanedPage, StitchedTableBlock

MAX_ALLOWED_CHUNK_TOKENS = 1024
_MAX_HEADING_LEN = 200
_MIN_GFM_TABLE_LINES = 2
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
_GFM_SEP_RE = re.compile(r"^\|(?:\s*:?-{3,}:?\s*\|)+\s*$")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?।])\s+")


@dataclass(frozen=True)
class ChunkerConfig:
    """Validated token-bounded chunking parameters (<= 1024 tokens)."""

    target_tokens: int = 640
    max_tokens: int = 768
    overlap_tokens: int = 96

    def __post_init__(self) -> None:
        if self.max_tokens < 1 or self.max_tokens > MAX_ALLOWED_CHUNK_TOKENS:
            msg = f"max_tokens must satisfy 1 <= max_tokens <= {MAX_ALLOWED_CHUNK_TOKENS}."
            raise ValueError(msg)
        if self.target_tokens < 1 or self.target_tokens > self.max_tokens:
            msg = "target_tokens must satisfy 1 <= target_tokens <= max_tokens."
            raise ValueError(msg)
        if self.overlap_tokens < 0 or self.overlap_tokens >= self.target_tokens:
            msg = "overlap_tokens must satisfy 0 <= overlap_tokens < target_tokens."
            raise ValueError(msg)


@dataclass(frozen=True)
class ChunkDraft:
    """Indexed retrieval chunk draft ready for ``document_chunks`` + ``chunk_embeddings``."""

    chunk_index: int
    primary_page: int
    page_numbers: list[int]
    table_group_id: str | None
    section_heading: str | None
    content: str
    embedding_text: str
    normalized_text: str
    token_count: int
    low_ocr_confidence: bool
    document_year: int | None
    tags: list[str]


@dataclass(frozen=True)
class _ParsedBlock:
    kind: str  # "heading" | "table" | "prose"
    text: str
    heading_level: int = 0
    table_index: int | None = None


def format_embedding_text(
    filename: str,
    section_heading: str | None,
    content: str,
) -> str:
    """Build deterministic contextual header + body text for embedding & reuse hashing."""
    clean_name = filename.strip()
    clean_heading = section_heading.strip() if section_heading else ""
    if clean_heading:
        header = f"[Document: {clean_name} | Section: {clean_heading}]"
    else:
        header = f"[Document: {clean_name}]"
    return f"{header}\n\n{content}"


def _normalize_table_key(markdown: str) -> str:
    lines = [ln.strip() for ln in to_nfc(markdown).splitlines() if ln.strip()]
    return "\n".join(lines)


def _is_table_row_line(line: str) -> bool:
    stripped = line.strip()
    return stripped.startswith("|") and "|" in stripped[1:]


def _is_gfm_separator(line: str) -> bool:
    return bool(_GFM_SEP_RE.match(line.strip()))


def _split_md_row(line: str) -> tuple[str, ...]:
    stripped = line.strip().removeprefix("|").removesuffix("|")
    return tuple(cell.strip().replace(r"\|", "|") for cell in stripped.split("|"))


def extract_gfm_tables_from_markdown(
    markdown: str,
    *,
    page_number: int,
) -> tuple[ParsedTable, ...]:
    """Reconstruct ``ParsedTable`` descriptors from stored GFM table blocks in page Markdown."""
    lines = to_nfc(markdown).replace("\r\n", "\n").splitlines()
    tables: list[ParsedTable] = []
    idx = 0
    table_index = 0
    while idx < len(lines) - 1:
        if _is_table_row_line(lines[idx]) and _is_gfm_separator(lines[idx + 1]):
            start = idx
            idx += 2
            while idx < len(lines) and _is_table_row_line(lines[idx]):
                idx += 1
            block_lines = lines[start:idx]
            headers = _split_md_row(block_lines[0])
            data_rows = tuple(_split_md_row(ln) for ln in block_lines[2:])
            col_count = max(len(headers), max((len(r) for r in data_rows), default=0))
            total_cells = max(1, (1 + len(data_rows)) * col_count)
            empty_cells = sum(1 for row in (headers, *data_rows) for c in row if not c.strip())
            tables.append(
                ParsedTable(
                    page_number=page_number,
                    table_index=table_index,
                    bbox=(0.0, float(start), 0.0, float(idx)),
                    headers=headers,
                    rows=data_rows,
                    column_count=col_count,
                    has_explicit_borders=True,
                    empty_cell_ratio=round(empty_cells / total_cells, 4),
                    markdown="\n".join(block_lines),
                )
            )
            table_index += 1
            continue
        idx += 1
    return tuple(tables)


def _parse_page_blocks(markdown: str) -> list[_ParsedBlock]:
    lines = to_nfc(markdown).replace("\r\n", "\n").splitlines()
    blocks: list[_ParsedBlock] = []
    prose_buf: list[str] = []
    table_counter = 0

    def _flush_prose() -> None:
        if not prose_buf:
            return
        joined = "\n".join(prose_buf).strip()
        prose_buf.clear()
        if joined:
            blocks.append(_ParsedBlock(kind="prose", text=joined))

    idx = 0
    while idx < len(lines):
        line = lines[idx]
        stripped = line.strip()
        if not stripped:
            _flush_prose()
            idx += 1
            continue

        heading_match = _HEADING_RE.match(stripped)
        if heading_match is not None:
            _flush_prose()
            blocks.append(
                _ParsedBlock(
                    kind="heading",
                    text=heading_match.group(2).strip(),
                    heading_level=len(heading_match.group(1)),
                )
            )
            idx += 1
            continue

        if idx + 1 < len(lines) and _is_table_row_line(line) and _is_gfm_separator(lines[idx + 1]):
            _flush_prose()
            start = idx
            idx += 2
            while idx < len(lines) and _is_table_row_line(lines[idx]):
                idx += 1
            blocks.append(
                _ParsedBlock(
                    kind="table",
                    text="\n".join(lines[start:idx]).strip(),
                    table_index=table_counter,
                )
            )
            table_counter += 1
            continue

        prose_buf.append(line.rstrip())
        idx += 1

    _flush_prose()
    return blocks


def _format_heading_path(stack: list[tuple[int, str]]) -> str | None:
    if not stack:
        return None
    joined = " > ".join(title for _, title in stack)
    if len(joined) <= _MAX_HEADING_LEN:
        return joined
    return joined[: _MAX_HEADING_LEN - 3].rstrip() + "..."


def _header_overhead_tokens(filename: str, section_heading: str | None) -> int:
    return estimate_text_tokens_sync(format_embedding_text(filename, section_heading, ""))


def _clip_to_max_tokens(text: str, budget_tokens: int) -> str:
    if budget_tokens <= 0 or not text:
        return ""
    if estimate_text_tokens_sync(text) <= budget_tokens:
        return text
    # Binary search longest character prefix fitting within token budget.
    low = 1
    high = len(text)
    best = ""
    while low <= high:
        mid = (low + high) // 2
        candidate = text[:mid].rstrip()
        if candidate and estimate_text_tokens_sync(candidate) <= budget_tokens:
            best = candidate
            low = mid + 1
        else:
            high = mid - 1
    return best or text[: max(1, budget_tokens * 2)]


def _split_oversized_unit(unit: str, budget_tokens: int) -> list[str]:
    if estimate_text_tokens_sync(unit) <= budget_tokens:
        return [unit]
    sentences = [s.strip() for s in _SENTENCE_SPLIT_RE.split(unit) if s.strip()]
    if len(sentences) > 1:
        out: list[str] = []
        for sent in sentences:
            out.extend(_split_oversized_unit(sent, budget_tokens))
        return out

    words = unit.split()
    if len(words) > 1:
        chunks: list[str] = []
        cur: list[str] = []
        for word in words:
            trial = " ".join([*cur, word])
            if cur and estimate_text_tokens_sync(trial) > budget_tokens:
                chunks.append(" ".join(cur))
                cur = [word]
            else:
                cur.append(word)
        if cur:
            tail = " ".join(cur)
            if estimate_text_tokens_sync(tail) > budget_tokens:
                chunks.append(_clip_to_max_tokens(tail, budget_tokens))
            else:
                chunks.append(tail)
        return chunks

    return [_clip_to_max_tokens(unit, budget_tokens)]


def _take_overlap_tail(units: Sequence[str], overlap_tokens: int) -> list[str]:
    if overlap_tokens <= 0 or not units:
        return []
    # Break trailing unit into sentence/word slices if a single unit exceeds overlap budget.
    selected: list[str] = []
    acc_tokens = 0
    for unit in reversed(units):
        toks = estimate_text_tokens_sync(unit)
        if toks <= overlap_tokens - acc_tokens:
            selected.append(unit)
            acc_tokens += toks
        elif not selected:
            words = unit.split()
            tail_words: list[str] = []
            for word in reversed(words):
                cand = " ".join([word, *tail_words])
                if estimate_text_tokens_sync(cand) > overlap_tokens:
                    break
                tail_words.insert(0, word)
            if tail_words:
                selected.append(" ".join(tail_words))
            break
        else:
            break
    selected.reverse()
    return selected


def _split_prose_windows(
    paragraphs: Sequence[str],
    *,
    target_budget: int,
    max_budget: int,
    overlap_tokens: int,
) -> list[str]:
    if not paragraphs:
        return []
    safe_target = max(16, min(target_budget, max_budget))
    safe_max = max(16, max_budget)
    effective_overlap = min(overlap_tokens, max(0, safe_target // 2))

    # Expand oversized paragraphs into sentence/word units up front.
    units: list[str] = []
    for para in paragraphs:
        cleaned = para.strip()
        if cleaned:
            units.extend(_split_oversized_unit(cleaned, safe_max))
    if not units:
        return []

    windows: list[str] = []
    cur: list[str] = []
    for unit in units:
        separator = "\n\n"
        trial = separator.join([*cur, unit]) if cur else unit
        if cur and estimate_text_tokens_sync(trial) > safe_target:
            # Allow finishing slightly past target_tokens only if within max_budget?
            # Flush at target boundary to preserve clean window sizes and overlap.
            windows.append(separator.join(cur))
            overlap = _take_overlap_tail(cur, effective_overlap)
            # Ensure overlap + new unit fits strictly within safe_max.
            while (
                overlap and estimate_text_tokens_sync(separator.join([*overlap, unit])) > safe_max
            ):
                overlap.pop(0)
            cur = [*overlap, unit]
        else:
            cur.append(unit)
    if cur:
        windows.append("\n\n".join(cur))
    return windows


def _split_table_by_rows(
    table_markdown: str,
    *,
    max_body_budget: int,
) -> list[str]:
    """Keep fitting tables atomic; split oversized GFM tables on row boundaries repeating header."""
    lines = [ln.strip() for ln in to_nfc(table_markdown).splitlines() if ln.strip()]
    if len(lines) < _MIN_GFM_TABLE_LINES or not _is_gfm_separator(lines[1]):
        return _split_prose_windows(
            ["\n".join(lines)],
            target_budget=max_body_budget,
            max_budget=max_body_budget,
            overlap_tokens=0,
        )

    full = "\n".join(lines)
    if estimate_text_tokens_sync(full) <= max_body_budget:
        return [full]

    header_block = f"{lines[0]}\n{lines[1]}"
    data_rows = lines[2:]
    if not data_rows:
        return [header_block]

    chunks: list[str] = []
    cur_rows: list[str] = []
    for row in data_rows:
        candidate = "\n".join([header_block, *cur_rows, row])
        if cur_rows and estimate_text_tokens_sync(candidate) > max_body_budget:
            chunks.append("\n".join([header_block, *cur_rows]))
            cur_rows = [row]
        else:
            cur_rows.append(row)
    if cur_rows:
        final = "\n".join([header_block, *cur_rows])
        if estimate_text_tokens_sync(final) > max_body_budget and len(cur_rows) == 1:
            # Single gigantic row: clip safely only as last resort to honor token cap.
            row_budget = max(8, max_body_budget - estimate_text_tokens_sync(header_block) - 2)
            chunks.append(f"{header_block}\n{_clip_to_max_tokens(cur_rows[0], row_budget)}")
        else:
            chunks.append(final)
    return chunks


def _build_stitched_lookup(
    stitched_tables: Sequence[StitchedTableBlock],
    page_tables: Mapping[int, Sequence[ParsedTable]] | None,
) -> tuple[
    dict[tuple[int, int], StitchedTableBlock],
    set[tuple[int, int]],
    dict[tuple[int, str], StitchedTableBlock],
    set[tuple[int, str]],
]:
    anchor_by_idx: dict[tuple[int, int], StitchedTableBlock] = {}
    skip_by_idx: set[tuple[int, int]] = set()
    anchor_by_md: dict[tuple[int, str], StitchedTableBlock] = {}
    skip_by_md: set[tuple[int, str]] = set()

    for block in stitched_tables:
        if not block.source_segments:
            continue
        first_seg = block.source_segments[0]
        anchor_by_idx[(first_seg.page_number, first_seg.table_index)] = block
        for seg in block.source_segments[1:]:
            skip_by_idx.add((seg.page_number, seg.table_index))

        if page_tables:
            for seg_pos, seg in enumerate(block.source_segments):
                tables_on_page = page_tables.get(seg.page_number, ())
                matched = next(
                    (t for t in tables_on_page if t.table_index == seg.table_index),
                    None,
                )
                if matched is None:
                    continue
                md_key = (seg.page_number, _normalize_table_key(matched.markdown))
                if seg_pos == 0:
                    anchor_by_md[md_key] = block
                else:
                    skip_by_md.add(md_key)

    return anchor_by_idx, skip_by_idx, anchor_by_md, skip_by_md


def chunk_document(  # noqa: C901, PLR0912, PLR0913, PLR0915
    pages: Sequence[CleanedPage],
    *,
    filename: str,
    stitched_tables: Sequence[StitchedTableBlock] = (),
    page_tables: Mapping[int, Sequence[ParsedTable]] | None = None,
    page_ocr_flags: Mapping[int, bool] | None = None,
    document_year: int | None = None,
    tags: Sequence[str] = (),
    config: ChunkerConfig | None = None,
    default_table_group_id: str | None = None,
) -> list[ChunkDraft]:
    """Chunk cleaned per-page Markdown with heading context, table stitching, and overlap."""
    cfg = config or ChunkerConfig()
    ocr_flags = page_ocr_flags or {}
    clean_tags = list(tags)
    ordered_pages = sorted(pages, key=lambda p: p.page_number)
    anchor_by_idx, skip_by_idx, anchor_by_md, skip_by_md = _build_stitched_lookup(
        stitched_tables, page_tables
    )

    heading_stack: list[tuple[int, str]] = []
    drafts: list[ChunkDraft] = []
    pending_prose: list[str] = []
    pending_pages: list[int] = []
    pending_heading: str | None = None

    def _emit_draft(
        *,
        content: str,
        primary_page: int,
        page_numbers: list[int],
        section_heading: str | None,
        table_group_id: str | None,
    ) -> None:
        clean_content = content.strip()
        if not clean_content:
            return
        unique_pages = sorted(set(page_numbers))
        emb_text = format_embedding_text(filename, section_heading, clean_content)
        tok_count = estimate_text_tokens_sync(emb_text)
        if tok_count > cfg.max_tokens:
            # Final defensive clip honoring max_tokens strictly.
            overhead = _header_overhead_tokens(filename, section_heading)
            clipped = _clip_to_max_tokens(clean_content, max(8, cfg.max_tokens - overhead - 2))
            clean_content = clipped
            emb_text = format_embedding_text(filename, section_heading, clean_content)
            tok_count = estimate_text_tokens_sync(emb_text)

        search_input = f"{section_heading} {clean_content}" if section_heading else clean_content
        normalized = normalize_for_search(search_input)
        low_ocr = any(ocr_flags.get(p, False) for p in unique_pages)
        drafts.append(
            ChunkDraft(
                chunk_index=len(drafts),
                primary_page=primary_page,
                page_numbers=unique_pages,
                table_group_id=table_group_id,
                section_heading=section_heading,
                content=clean_content,
                embedding_text=emb_text,
                normalized_text=normalized,
                token_count=tok_count,
                low_ocr_confidence=low_ocr,
                document_year=document_year,
                tags=list(clean_tags),
            )
        )

    def _flush_prose() -> None:
        if not pending_prose:
            return
        heading = pending_heading
        overhead = _header_overhead_tokens(filename, heading)
        max_body = max(16, cfg.max_tokens - overhead - 2)
        target_body = max(16, min(cfg.target_tokens - overhead - 2, max_body))
        windows = _split_prose_windows(
            pending_prose,
            target_budget=target_body,
            max_budget=max_body,
            overlap_tokens=cfg.overlap_tokens,
        )
        unique_pages = sorted(set(pending_pages))
        primary = unique_pages[0]
        for window in windows:
            _emit_draft(
                content=window,
                primary_page=primary,
                page_numbers=unique_pages,
                section_heading=heading,
                table_group_id=None,
            )
        pending_prose.clear()
        pending_pages.clear()

    for page in ordered_pages:
        if page.extraction_mode == "skipped_blank" or not page.markdown_content.strip():
            continue
        blocks = _parse_page_blocks(page.markdown_content)
        for block in blocks:
            if block.kind == "heading":
                _flush_prose()
                while heading_stack and heading_stack[-1][0] >= block.heading_level:
                    heading_stack.pop()
                heading_stack.append((block.heading_level, block.text))
                pending_heading = _format_heading_path(heading_stack)
                continue

            if block.kind == "table":
                _flush_prose()
                md_key = (page.page_number, _normalize_table_key(block.text))
                idx_key = (
                    (page.page_number, block.table_index)
                    if block.table_index is not None
                    else (-1, -1)
                )
                if md_key in skip_by_md or (not anchor_by_md and idx_key in skip_by_idx):
                    continue

                stitched = anchor_by_md.get(md_key) or (
                    anchor_by_idx.get(idx_key) if not anchor_by_md else None
                )
                heading = _format_heading_path(heading_stack)
                overhead = _header_overhead_tokens(filename, heading)
                max_body = max(16, cfg.max_tokens - overhead - 2)

                if stitched is not None:
                    tbl_chunks = _split_table_by_rows(
                        stitched.markdown_content,
                        max_body_budget=max_body,
                    )
                    for tc in tbl_chunks:
                        _emit_draft(
                            content=tc,
                            primary_page=stitched.primary_page,
                            page_numbers=list(stitched.page_numbers),
                            section_heading=heading,
                            table_group_id=stitched.table_group_id,
                        )
                else:
                    tbl_id = default_table_group_id or (
                        f"tbl_p{page.page_number}_t{block.table_index or 0}"
                    )
                    tbl_chunks = _split_table_by_rows(block.text, max_body_budget=max_body)
                    for tc in tbl_chunks:
                        _emit_draft(
                            content=tc,
                            primary_page=page.page_number,
                            page_numbers=[page.page_number],
                            section_heading=heading,
                            table_group_id=tbl_id,
                        )
                continue

            # Flush prose when heading or page changes so prose citations always point to the
            # exact source page (cross-page tables stitch separately via StitchedTableBlock).
            current_heading = _format_heading_path(heading_stack)
            if pending_prose and (
                current_heading != pending_heading or page.page_number not in pending_pages
            ):
                _flush_prose()
            pending_heading = current_heading
            pending_prose.append(block.text)
            if page.page_number not in pending_pages:
                pending_pages.append(page.page_number)

    _flush_prose()
    return drafts
