from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING
from uuid import UUID

from provena.retrieval.contracts import CitationRecord

if TYPE_CHECKING:
    from collections.abc import Sequence

    from provena.agent.synthesizer import CandidatePoolEntry

DEFAULT_MAX_EXCERPT_CHARS = 500
_INLINE_MARKER_RE = re.compile(r"\[\[([^\[\]\s]+)\]\]")
_DOUBLE_GROUPED_MARKER_RE = re.compile(r"\[\[\s*([cC]\d+(?:\s*[,;]\s*[cC]\d+|\s+[cC]\d+)*)\s*\]\]")
_SINGLE_CITE_MARKER_RE = re.compile(r"(?<!\[)\[\s*([cC]\d+(?:\s*[,;]\s*[cC]\d+)*)\s*\](?!\]|\(|\[)")
_KEY_TOKEN_RE = re.compile(r"[cC]\d+")
_MULTISPACE_RE = re.compile(r"[ \t]{2,}")
_SPACE_BEFORE_PUNCT_RE = re.compile(r"[ \t]+([,.;:!?])")


@dataclass(frozen=True)
class ProposedCitation:
    """Optional structured citation claim emitted by the synthesis model for metadata audit."""

    citation_key: str
    primary_page: int
    page_numbers: tuple[int, ...]
    document_id: str | None = None
    chunk_id: str | None = None


@dataclass(frozen=True)
class VerificationResult:
    """Deterministic post-generation citation verification output."""

    cleaned_markdown: str
    verified_citations: tuple[CitationRecord, ...]
    stripped_markers: tuple[str, ...]
    rejected_citations: tuple[str, ...]
    referenced_count: int


def _normalize_pages(pages: Sequence[int], fallback_primary: int) -> tuple[int, ...]:
    unique = tuple(dict.fromkeys(int(p) for p in pages if isinstance(p, int) and p >= 1))
    return unique or (max(1, fallback_primary),)


def _normalize_inline_markers(text: str) -> str:
    """Normalize common valid LLM citation variants into canonical `[[cN]]` markers.

    Handles `[[C1]]`, `[[c1, c2]]`, `[[c1 c2]]`, `[c1]`, and `[c1, c2]` without touching
    Markdown links (`[text](url)`), reference links (`[text][ref]`), or non-chunk brackets.
    """

    def _expand(match: re.Match[str]) -> str:
        keys = _KEY_TOKEN_RE.findall(match.group(1))
        return " ".join(f"[[{k.lower()}]]" for k in keys)

    normalized = _DOUBLE_GROUPED_MARKER_RE.sub(_expand, text)
    return _SINGLE_CITE_MARKER_RE.sub(_expand, normalized)


def _metadata_matches_candidate(
    proposed: ProposedCitation,
    entry: CandidatePoolEntry,
) -> bool:
    """Verify every provided identifier and page number strictly against candidate pool chunk.

    `document_id` and `chunk_id` are optional because the prompt identifies evidence blocks by
    `id="cN"` rather than forcing LLMs to echo 36-char UUIDs. Whenever provided, they MUST match.
    """
    chunk = entry.chunk
    if proposed.document_id is not None and proposed.document_id.strip():
        try:
            prop_doc_id = UUID(proposed.document_id.strip())
        except (ValueError, AttributeError):
            return False
        if prop_doc_id != chunk.document_id:
            return False
    if proposed.chunk_id is not None and proposed.chunk_id.strip():
        try:
            prop_chunk_id = UUID(proposed.chunk_id.strip())
        except (ValueError, AttributeError):
            return False
        if prop_chunk_id != chunk.chunk_id:
            return False
    expected_primary = max(1, chunk.primary_page)
    if proposed.primary_page != expected_primary:
        return False
    expected_pages = set(_normalize_pages(chunk.page_numbers, expected_primary))
    prop_pages = {p for p in proposed.page_numbers if isinstance(p, int) and p >= 1}
    return bool(prop_pages) and prop_pages == expected_pages


def _clean_spacing_per_line(text: str) -> str:
    """Collapse leftover spaces after marker stripping without touching Markdown tables."""
    cleaned_lines: list[str] = []
    for line in text.splitlines():
        if line.lstrip().startswith("|"):
            cleaned_lines.append(line)
            continue
        compact = _MULTISPACE_RE.sub(" ", line)
        compact = _SPACE_BEFORE_PUNCT_RE.sub(r"\1", compact)
        cleaned_lines.append(compact.rstrip())
    return "\n".join(cleaned_lines)


def _citation_from_entry(entry: CandidatePoolEntry, *, max_excerpt_chars: int) -> CitationRecord:
    chunk = entry.chunk
    primary_page = max(1, chunk.primary_page)
    pages = _normalize_pages(chunk.page_numbers, primary_page)
    excerpt = chunk.content.strip()[:max_excerpt_chars] or chunk.document_filename
    return CitationRecord(
        citation_key=entry.citation_key,
        document_id=chunk.document_id,
        document_filename=chunk.document_filename,
        chunk_id=chunk.chunk_id,
        primary_page=primary_page,
        page_numbers=pages,
        section_heading=chunk.section_heading,
        excerpt=excerpt,
        low_ocr_confidence=chunk.low_ocr_confidence,
        verified=True,
    )


def _strip_all_markers(content_markdown: str) -> VerificationResult:
    stripped_on_abstain: list[str] = []

    def _strip_all(match: re.Match[str]) -> str:
        key = match.group(1)
        if key not in stripped_on_abstain:
            stripped_on_abstain.append(key)
        return ""

    cleaned = _clean_spacing_per_line(_INLINE_MARKER_RE.sub(_strip_all, content_markdown))
    return VerificationResult(
        cleaned_markdown=cleaned,
        verified_citations=(),
        stripped_markers=tuple(stripped_on_abstain),
        rejected_citations=(),
        referenced_count=0,
    )


def verify_citations(
    content_markdown: str,
    candidate_pool: Sequence[CandidatePoolEntry],
    *,
    proposed_citations: Sequence[ProposedCitation] = (),
    abstained: bool = False,
    max_excerpt_chars: int = DEFAULT_MAX_EXCERPT_CHARS,
) -> VerificationResult:
    """Deterministically validate every emitted citation against the exact retrieved pool.

    Preserves canonical `[[cN]]` keys 1:1 (never renumbers). Strips phantom markers and
    rejects any proposed citation whose document_id, chunk_id, primary_page, or page_numbers[]
    does not match the exact candidate chunk.
    """
    normalized_markdown = _normalize_inline_markers(content_markdown)
    if abstained:
        return _strip_all_markers(normalized_markdown)

    pool_by_key: dict[str, CandidatePoolEntry] = {e.citation_key: e for e in candidate_pool}
    rejected: list[str] = []
    blocked_keys: set[str] = set()

    for prop in proposed_citations:
        key = prop.citation_key.strip().lower()
        entry = pool_by_key.get(key)
        if entry is None or not _metadata_matches_candidate(prop, entry):
            blocked_keys.add(key)
            if key not in rejected:
                rejected.append(key)

    valid_keys_used: list[str] = []
    stripped: list[str] = []

    def _filter_marker(match: re.Match[str]) -> str:
        key = match.group(1)
        if key in blocked_keys or key not in pool_by_key:
            if key not in stripped:
                stripped.append(key)
            return ""
        if key not in valid_keys_used:
            valid_keys_used.append(key)
        return match.group(0)

    cleaned = _clean_spacing_per_line(_INLINE_MARKER_RE.sub(_filter_marker, normalized_markdown))
    verified = tuple(
        _citation_from_entry(pool_by_key[key], max_excerpt_chars=max_excerpt_chars)
        for key in valid_keys_used
    )
    return VerificationResult(
        cleaned_markdown=cleaned,
        verified_citations=verified,
        stripped_markers=tuple(stripped),
        rejected_citations=tuple(rejected),
        referenced_count=len(valid_keys_used),
    )
