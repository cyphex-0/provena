from __future__ import annotations

import json
import re
import time
from dataclasses import replace
from decimal import ROUND_HALF_UP, Decimal
from typing import TYPE_CHECKING

from pydantic import BaseModel, ValidationError

from provena.retrieval.fusion import apply_multi_doc_diversity

if TYPE_CHECKING:
    from collections.abc import Sequence

    from provena.providers.adapters.base import ChatResponse, TokenUsage
    from provena.retrieval.hybrid import RetrievedChunk

_USD_QUANT = Decimal("0.000001")
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]+")
_UNTRUSTED_TAG_RE = re.compile(r"<(\s*/?\s*untrusted_evidence\b)", re.IGNORECASE)
_OUTER_JSON_FENCE_RE = re.compile(
    r"^\s*```(?:json)?\s*\n(.*?)\n```\s*$",
    re.DOTALL | re.IGNORECASE,
)


def elapsed_ms(start_perf: float) -> int:
    """Return non-negative elapsed milliseconds from a monotonic perf_counter mark."""
    return max(0, int((time.perf_counter() - start_perf) * 1000))


def escape_untrusted_text(text: str) -> str:
    """Neutralize <untrusted_evidence> breakout tags case-insensitively inside evidence text."""
    if not text:
        return ""
    return _UNTRUSTED_TAG_RE.sub(r"&lt;\1", text)


def escape_xml_attr(value: str) -> str:
    """Sanitize XML opening-tag attribute values against quote, tag, and newline breakouts."""
    if not value:
        return ""
    cleaned = _CONTROL_CHARS_RE.sub(" ", value).strip()
    return (
        cleaned.replace("&", "&amp;")
        .replace('"', "&quot;")
        .replace("'", "&apos;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def truncate_preserving_head(text: str, max_chars: int) -> str:
    """Truncate text to at most max_chars while preserving leading headings/codes/dates."""
    if max_chars <= 0:
        return ""
    if len(text) <= max_chars:
        return text
    if max_chars <= 3:  # noqa: PLR2004
        return text[:max_chars]
    return f"{text[: max_chars - 3].rstrip()}..."


def wrap_untrusted_evidence(
    citation_key: str,
    chunk: RetrievedChunk,
    *,
    max_chars: int | None = None,
) -> str:
    """Wrap a retrieved chunk in escaped <untrusted_evidence ...> delimiter tags."""
    pages = ",".join(str(p) for p in dict.fromkeys(p for p in chunk.page_numbers if p >= 1))
    if not pages:
        pages = str(max(1, chunk.primary_page))
    year_str = str(chunk.document_year) if chunk.document_year is not None else ""
    date_str = chunk.document_date.isoformat() if chunk.document_date is not None else ""
    low_ocr_str = "true" if chunk.low_ocr_confidence else "false"
    body = (
        chunk.content if max_chars is None else truncate_preserving_head(chunk.content, max_chars)
    )
    safe_body = escape_untrusted_text(body)

    attrs = (
        f'id="{escape_xml_attr(citation_key)}" '
        f'file="{escape_xml_attr(chunk.document_filename)}" '
        f'primary_page="{max(1, chunk.primary_page)}" '
        f'page_numbers="{escape_xml_attr(pages)}" '
        f'year="{escape_xml_attr(year_str)}" '
        f'date="{escape_xml_attr(date_str)}" '
        f'low_ocr="{low_ocr_str}"'
    )
    return f"<untrusted_evidence {attrs}>\n{safe_body}\n</untrusted_evidence>"


def bound_evidence_for_fast_router(
    chunks: Sequence[RetrievedChunk],
    *,
    max_chunks: int = 8,
    max_chars_per_chunk: int = 800,
    max_per_document: int = 2,
) -> list[RetrievedChunk]:
    """Bound & diversify chunk slice sent to low-TPM fast_router (grader/conflict checks)."""
    if not chunks or max_chunks <= 0:
        return []
    selected, _ = apply_multi_doc_diversity(
        chunks,
        top_k=max_chunks,
        max_per_document=max(1, max_per_document),
    )
    return [
        replace(chunk, content=truncate_preserving_head(chunk.content, max_chars_per_chunk))
        for chunk in selected
    ]


def parse_structured_payload[ModelT: BaseModel](
    response: ChatResponse,
    model_cls: type[ModelT],
) -> ModelT | None:
    """Validate structured JSON output from parsed_json or raw text (optional JSON fence)."""
    candidate: object = response.parsed_json
    if candidate is None:
        raw = response.text.strip()
        if not raw:
            return None
        match = _OUTER_JSON_FENCE_RE.match(raw)
        if match is not None:
            raw = match.group(1).strip()
        try:
            candidate = json.loads(raw)
        except ValueError:
            return None
    if not isinstance(candidate, dict):
        return None
    try:
        return model_cls.model_validate(candidate)
    except ValidationError:
        return None


def sum_usage_and_cost(
    usages: Sequence[TokenUsage],
    costs: Sequence[Decimal | None],
) -> tuple[int, int, Decimal | None]:
    """Aggregate input/output tokens and optional USD cost across multiple LLM calls."""
    total_in = sum(max(0, u.input_tokens) for u in usages)
    total_out = sum(max(0, u.output_tokens) for u in usages)
    known = [c for c in costs if c is not None]
    total_cost: Decimal | None = (
        sum(known, start=Decimal(0)).quantize(_USD_QUANT, rounding=ROUND_HALF_UP) if known else None
    )
    return total_in, total_out, total_cost
