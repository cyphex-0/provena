from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

from provena.core.logging import redact_text, redact_value
from provena.core.normalization import to_nfc

if TYPE_CHECKING:
    from collections.abc import Sequence
    from decimal import Decimal
    from uuid import UUID

_EN_DASH = "\u2013"

_INLINE_CITATION_RE = re.compile(r"\[\[\s*(c\d+)\s*\]\]", re.IGNORECASE)
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]")
_FILENAME_UNSAFE_RE = re.compile(r'[\\/:*?"<>|;\r\n]+')
_WHITESPACE_RE = re.compile(r"\s+")
_MAX_FILENAME_STEM_LEN = 80

_CONFIDENCE_LABELS: dict[str, str] = {
    "high": "High",
    "medium": "Medium",
    "not_found": "Not Found",
}

_CONFLICT_LABELS: dict[str, str] = {
    "none": "None",
    "update_detected": "Update Detected",
    "unresolved_conflict": "Unresolved Conflict",
}


@dataclass(frozen=True)
class ExportCitationData:
    """Verified citation enriched with document year and page extraction modes."""

    citation_key: str
    document_id: UUID | None
    document_filename: str
    primary_page: int
    page_numbers: tuple[int, ...]
    section_heading: str | None
    excerpt: str
    low_ocr_confidence: bool
    document_year: int | None = None
    extraction_modes: tuple[str, ...] = ()


@dataclass(frozen=True)
class ExportMessageData:
    """Persisted message DTO prepared for Markdown or PDF report export."""

    id: UUID
    role: str
    content_markdown: str
    status: str
    confidence: str | None
    cross_checked_doc_count: int
    conflict_status: str
    conflict_summary: dict[str, Any] | None
    abstained: bool
    is_cached_demo: bool
    pipeline_mode: str
    provider_id: str | None
    model_id: str | None
    latency_ms: int | None
    input_tokens: int
    output_tokens: int
    estimated_cost_usd: Decimal | None
    citations: tuple[ExportCitationData, ...]
    created_at: datetime
    question_prompt: str | None = None


@dataclass(frozen=True)
class ExportConversationData:
    """Full single-answer or multi-turn conversation payload for report export."""

    id: UUID
    title: str
    workspace_name: str
    messages: tuple[ExportMessageData, ...]
    exported_at: datetime


@dataclass(frozen=True)
class BibliographyEntry:
    """Deduplicated source citation row shared by Markdown and PDF exporters."""

    index: int
    document_filename: str
    page_ranges: str
    document_year: str
    extraction_modes: str
    low_ocr_confidence: bool


def _clean_text(raw: str) -> str:
    return redact_text(to_nfc(raw))


def _clean_optional_text(raw: str | None) -> str | None:
    if raw is None:
        return None
    cleaned = _clean_text(raw)
    return cleaned or None


def _escape_md_cell(value: str) -> str:
    return value.replace("\\", "\\\\").replace("|", "\\|").replace("\r", " ").replace("\n", " ")


def format_page_ranges(pages: Sequence[int]) -> str:
    """Collapse sorted unique positive page numbers into human-readable ranges (e.g. 1-3, 5)."""
    unique = sorted({p for p in pages if isinstance(p, int) and p >= 1})
    if not unique:
        return "—"
    ranges: list[str] = []
    start = prev = unique[0]
    for page in unique[1:]:
        if page == prev + 1:
            prev = page
            continue
        ranges.append(str(start) if start == prev else f"{start}{_EN_DASH}{prev}")
        start = prev = page
    ranges.append(str(start) if start == prev else f"{start}{_EN_DASH}{prev}")
    return ", ".join(ranges)


def format_inline_citations(
    markdown: str,
    citations: Sequence[ExportCitationData],
) -> str:
    """Replace verified ``[[cN]]`` markers with readable labels and strip phantom markers."""
    if not markdown:
        return ""
    by_key: dict[str, ExportCitationData] = {}
    for cit in citations:
        norm_key = cit.citation_key.strip().lower()
        if norm_key and norm_key not in by_key:
            by_key[norm_key] = cit

    def _replace(match: re.Match[str]) -> str:
        norm_key = match.group(1).lower()
        cit = by_key.get(norm_key)
        if cit is None:
            return ""
        page_label = format_page_ranges(cit.page_numbers or (cit.primary_page,))
        return f"[{cit.citation_key}: {cit.document_filename}, p. {page_label}]"

    replaced = _INLINE_CITATION_RE.sub(_replace, markdown)
    # Collapse double spaces left after removing phantom markers without altering newlines.
    return re.sub(r" {2,}(?=[.,;:!?]|$)", "", replaced).replace(" .", ".").replace(" ,", ",")


def scrub_export_citation(cit: ExportCitationData) -> ExportCitationData:
    """Apply secret redaction to every text field on an export citation."""
    safe_pages = tuple(sorted({int(p) for p in cit.page_numbers if isinstance(p, int) and p >= 1}))
    if not safe_pages:
        safe_pages = (max(1, int(cit.primary_page)),)
    safe_modes = tuple(
        sorted({redact_text(m).strip() for m in cit.extraction_modes if m and m.strip()})
    )
    return replace(
        cit,
        citation_key=_clean_text(cit.citation_key).strip(),
        document_filename=_clean_text(cit.document_filename).strip() or "Untitled document",
        primary_page=max(1, int(cit.primary_page)),
        page_numbers=safe_pages,
        section_heading=_clean_optional_text(cit.section_heading),
        excerpt=_clean_text(cit.excerpt),
        extraction_modes=safe_modes,
    )


def scrub_export_message(msg: ExportMessageData) -> ExportMessageData:
    """Recursively redact secrets across message text, conflict summaries, prompts & citations."""
    safe_conflict: dict[str, Any] | None = None
    if isinstance(msg.conflict_summary, dict):
        scrubbed = redact_value(msg.conflict_summary)
        if isinstance(scrubbed, dict):
            safe_conflict = scrubbed
    return replace(
        msg,
        content_markdown=_clean_text(msg.content_markdown),
        conflict_summary=safe_conflict,
        provider_id=_clean_optional_text(msg.provider_id),
        model_id=_clean_optional_text(msg.model_id),
        question_prompt=_clean_optional_text(msg.question_prompt),
        citations=tuple(scrub_export_citation(c) for c in msg.citations),
    )


def scrub_export_conversation(conversation: ExportConversationData) -> ExportConversationData:
    """Return a copy of ExportConversationData with every string field secret-scrubbed."""
    return replace(
        conversation,
        title=_clean_text(conversation.title).strip() or "Provena Report",
        workspace_name=_clean_text(conversation.workspace_name).strip() or "Workspace",
        messages=tuple(scrub_export_message(m) for m in conversation.messages),
    )


def build_message_export_data(
    message: ExportMessageData,
    *,
    workspace_name: str,
    conversation_title: str,
    exported_at: datetime | None = None,
) -> ExportConversationData:
    """Wrap a single message into ExportConversationData for shared Markdown/PDF rendering."""
    ts = exported_at if exported_at is not None else datetime.now(UTC)
    return ExportConversationData(
        id=message.id,
        title=conversation_title,
        workspace_name=workspace_name,
        messages=(message,),
        exported_at=ts,
    )


def _accumulate_citation_entry(entry: dict[str, Any], cit: ExportCitationData) -> None:
    for page in cit.page_numbers or (cit.primary_page,):
        if isinstance(page, int) and page >= 1:
            entry["pages"].add(page)
    if entry["year"] is None and cit.document_year is not None:
        entry["year"] = cit.document_year
    for mode in cit.extraction_modes:
        if mode and mode.strip():
            entry["modes"].add(mode.strip())
    if cit.low_ocr_confidence:
        entry["low_ocr"] = True


def build_bibliography_entries(
    messages: Sequence[ExportMessageData],
) -> tuple[BibliographyEntry, ...]:
    """Deduplicate cited sources across messages, merging pages, years, and extraction modes."""
    grouped: dict[tuple[str, str], dict[str, Any]] = {}
    for msg in messages:
        for cit in msg.citations:
            key = (
                ("id", str(cit.document_id))
                if cit.document_id is not None
                else ("name", cit.document_filename.strip().lower())
            )
            entry = grouped.setdefault(
                key,
                {
                    "filename": cit.document_filename,
                    "pages": set(),
                    "year": cit.document_year,
                    "modes": set(),
                    "low_ocr": False,
                },
            )
            _accumulate_citation_entry(entry, cit)

    sorted_items = sorted(grouped.values(), key=lambda e: str(e["filename"]).lower())
    results: list[BibliographyEntry] = []
    for idx, item in enumerate(sorted_items, start=1):
        modes: set[str] = item["modes"]
        year_val = item["year"]
        results.append(
            BibliographyEntry(
                index=idx,
                document_filename=str(item["filename"]),
                page_ranges=format_page_ranges(sorted(item["pages"])),
                document_year=str(year_val) if year_val is not None else "—",
                extraction_modes=", ".join(sorted(modes)) if modes else "unknown",
                low_ocr_confidence=bool(item["low_ocr"]),
            )
        )
    return tuple(results)


def extract_conflict_lines(
    conflict_summary: dict[str, Any] | None,
) -> tuple[str | None, list[str]]:
    """Extract sanitized summary headline and per-item comparison bullets."""
    if not isinstance(conflict_summary, dict):
        return None, []
    summary_raw = conflict_summary.get("summary")
    summary = (
        str(summary_raw).strip() if isinstance(summary_raw, str) and summary_raw.strip() else None
    )
    bullets: list[str] = []
    raw_items = conflict_summary.get("items")
    if isinstance(raw_items, list):
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            topic = str(item.get("topic") or item.get("field") or "Point").strip()
            old_val = item.get("old_value")
            new_val = item.get("new_value")
            resolution = str(item.get("resolution") or "").strip()
            if old_val is not None or new_val is not None:
                old_disp = old_val if old_val is not None else "—"
                new_disp = new_val if new_val is not None else "—"
                detail = f"{topic}: {old_disp} -> {new_disp}"
            else:
                detail = str(item.get("description") or topic).strip()
            if resolution:
                detail = f"{detail} ({resolution})"
            bullets.append(redact_text(detail))
    return (redact_text(summary) if summary else None), bullets


def format_message_badges(msg: ExportMessageData) -> list[tuple[str, str]]:
    """Return ordered (label, value) metadata badges for assistant answers."""
    badges: list[tuple[str, str]] = []
    if msg.confidence is not None:
        badges.append(("Confidence", _CONFIDENCE_LABELS.get(msg.confidence, msg.confidence)))
    if msg.cross_checked_doc_count > 1:
        badges.append(("Cross-Check", f"Cross-Checked across {msg.cross_checked_doc_count} Docs"))
    elif msg.cross_checked_doc_count == 1:
        badges.append(("Cross-Check", "1 Document"))
    if msg.conflict_status != "none":
        badges.append(("Conflict", _CONFLICT_LABELS.get(msg.conflict_status, msg.conflict_status)))
    if msg.abstained:
        badges.append(("Status", "Abstained (No Supported Evidence)"))
    if msg.is_cached_demo:
        badges.append(("Source", "Cached Demo Snapshot"))
    if any(c.low_ocr_confidence for c in msg.citations):
        badges.append(("OCR Warning", "Low OCR Confidence Cited"))
    if msg.status in {"stopped", "error"}:
        badges.append(("Generation", msg.status.title()))
    return badges


def format_transparency_line(msg: ExportMessageData) -> str:
    """Format model, provider, latency, token counts, and estimated USD cost."""
    parts: list[str] = []
    if msg.provider_id and msg.model_id:
        parts.append(f"Model: {msg.provider_id}/{msg.model_id}")
    elif msg.model_id:
        parts.append(f"Model: {msg.model_id}")
    elif msg.provider_id:
        parts.append(f"Provider: {msg.provider_id}")
    parts.append(f"Pipeline: {msg.pipeline_mode}")
    if msg.latency_ms is not None:
        parts.append(f"Latency: {msg.latency_ms / 1000.0:.2f}s ({msg.latency_ms} ms)")
    if msg.input_tokens or msg.output_tokens:
        parts.append(f"Tokens: {msg.input_tokens} in / {msg.output_tokens} out")
    if msg.estimated_cost_usd is not None:
        parts.append(f"Est. Cost: ${msg.estimated_cost_usd:.6f}")
    else:
        parts.append("Est. Cost: N/A")
    return " | ".join(parts)


def _render_assistant_section(msg: ExportMessageData, lines: list[str]) -> None:
    if msg.question_prompt:
        lines.extend(["## Question", "", msg.question_prompt, ""])
    lines.extend(["## Answer", ""])

    badges = format_message_badges(msg)
    if badges:
        lines.append(" · ".join(f"**{label}:** {value}" for label, value in badges))
        lines.append("")

    if msg.conflict_status != "none":
        headline, bullets = extract_conflict_lines(msg.conflict_summary)
        if headline:
            lines.append(f"> **Conflict / Update Note:** {headline}")
            lines.extend(f"> - {bullet}" for bullet in bullets)
            lines.append("")

    rendered_body = format_inline_citations(msg.content_markdown, msg.citations)
    lines.append(rendered_body if rendered_body.strip() else "*No answer content recorded.*")
    lines.extend(["", f"*{format_transparency_line(msg)}*", ""])


def export_conversation_markdown(conversation: ExportConversationData) -> str:
    """Render a full conversation (or wrapped single answer) to secret-scrubbed Markdown."""
    safe = scrub_export_conversation(conversation)
    exported_iso = safe.exported_at.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")
    lines: list[str] = [
        f"# {safe.title}",
        "",
        f"- **Workspace:** {safe.workspace_name}",
        f"- **Exported:** {exported_iso}",
        "",
        "---",
        "",
    ]

    if not safe.messages:
        lines.extend(["*No messages in this conversation yet.*", ""])
    else:
        for idx, msg in enumerate(safe.messages):
            if idx > 0:
                lines.extend(["---", ""])
            if msg.role == "user":
                lines.extend(["## Question", "", msg.content_markdown or "*Empty prompt.*", ""])
            else:
                _render_assistant_section(msg, lines)

    bibliography = build_bibliography_entries(safe.messages)
    if bibliography:
        lines.extend(
            [
                "---",
                "",
                "## Sources / Bibliography",
                "",
                "| # | File | Page(s) | Year | Extraction Mode | OCR Note |",
                "| :--- | :--- | :--- | :--- | :--- | :--- |",
            ]
        )
        for entry in bibliography:
            ocr_note = "Low OCR" if entry.low_ocr_confidence else "OK"
            lines.append(
                f"| {entry.index} | {_escape_md_cell(entry.document_filename)} "
                f"| {entry.page_ranges} | {entry.document_year} "
                f"| {_escape_md_cell(entry.extraction_modes)} | {ocr_note} |"
            )
        lines.append("")

    # Final defense-in-depth secret redaction pass over rendered output.
    return redact_text("\n".join(lines))


def export_message_markdown(
    message: ExportMessageData,
    *,
    workspace_name: str,
    conversation_title: str,
    exported_at: datetime | None = None,
) -> str:
    """Render a single answer export to secret-scrubbed Markdown with bibliography."""
    data = build_message_export_data(
        message,
        workspace_name=workspace_name,
        conversation_title=conversation_title,
        exported_at=exported_at,
    )
    return export_conversation_markdown(data)


def build_safe_export_filename(title: str, *, suffix: str, ext: str) -> str:
    """Sanitize a user-provided conversation title into a safe download filename."""
    clean_ext = ext.lstrip(".").lower()
    normalized = _CONTROL_CHAR_RE.sub("", to_nfc(title))
    sanitized = _FILENAME_UNSAFE_RE.sub("_", normalized)
    sanitized = _WHITESPACE_RE.sub(" ", sanitized).strip(" ._")
    if not sanitized:
        sanitized = "provena-export"
    stem = sanitized[:_MAX_FILENAME_STEM_LEN].rstrip(" ._") or "provena-export"
    clean_suffix = _FILENAME_UNSAFE_RE.sub("_", suffix).strip(" ._")
    if clean_suffix:
        return f"{stem}-{clean_suffix}.{clean_ext}"
    return f"{stem}.{clean_ext}"


def build_safe_attachment_disposition(filename: str) -> str:
    """Build RFC 5987 Content-Disposition attachment header with safe ASCII fallback."""
    clean_name = _CONTROL_CHAR_RE.sub("", to_nfc(filename)).replace('"', "_").replace(";", "_")
    clean_name = clean_name.replace("\\", "_").replace("/", "_").strip() or "provena-export"
    ext = ""
    if "." in clean_name:
        _, _, raw_ext = clean_name.rpartition(".")
        ext = f".{raw_ext}" if raw_ext else ""
    ascii_raw = clean_name.encode("ascii", errors="ignore").decode("ascii").strip()
    ascii_stem = ascii_raw.rpartition(".")[0] if "." in ascii_raw else ascii_raw
    ascii_safe = ascii_raw if ascii_stem.strip(" ._-") else f"provena-export{ext}"
    utf8_encoded = quote(clean_name, safe="")
    return f"attachment; filename=\"{ascii_safe}\"; filename*=UTF-8''{utf8_encoded}"
