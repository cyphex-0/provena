from __future__ import annotations

import regex

from provena.core.errors import ProvenaValidationError
from provena.core.normalization import to_nfc

INVALID_PROMPT_MESSAGE = "Please enter a clear question about your documents."
_MEANINGFUL_CHAR_RE = regex.compile(r"[\p{L}\p{N}]")


def has_meaningful_content(text: str) -> bool:
    """Return True iff text contains at least one Unicode letter or number (\\p{L}|\\p{N})."""
    return bool(_MEANINGFUL_CHAR_RE.search(text))


def validate_prompt_text(text: str, *, max_chars: int | None = None) -> str:
    """Validate and NFC-normalize a prompt across Bengali, English, and mixed queries."""
    if max_chars is not None and max_chars <= 0:
        msg = "max_chars must be a positive integer."
        raise ValueError(msg)

    normalized = to_nfc(text).strip()
    if not has_meaningful_content(normalized):
        raise ProvenaValidationError(INVALID_PROMPT_MESSAGE)
    if max_chars is not None and len(normalized) > max_chars:
        msg = f"Prompt exceeds maximum length of {max_chars} characters."
        raise ProvenaValidationError(
            msg,
            details={"max_chars": max_chars, "actual_chars": len(normalized)},
        )
    return normalized
