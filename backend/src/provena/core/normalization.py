from __future__ import annotations

import re
import unicodedata

BENGALI_TO_ASCII_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")
_BENGALI_DIGIT_RE = re.compile(r"[০-৯]")  # noqa: RUF001
_WHITESPACE_RE = re.compile(r"\s+")
_CODE_TOKEN_RE = re.compile(
    r"(?<![A-Za-z0-9_/\-])"
    r"(?:[A-Za-z0-9]+(?:[-_/][A-Za-z0-9]+)+)"
    r"(?![A-Za-z0-9_/\-])"
)
# Preserve Bengali ZWJ (U+200D) and ZWNJ (U+200C) used in conjunct shaping.
_PRESERVED_FORMAT_CHARS: frozenset[str] = frozenset({"\u200c", "\u200d"})


def to_nfc(text: str) -> str:
    """Return Unicode NFC normalized form."""
    return unicodedata.normalize("NFC", text)


def fold_bengali_numerals(text: str) -> str:
    """Fold Bengali digits (০-৯) to ASCII digits (0-9)."""  # noqa: RUF002
    return text.translate(BENGALI_TO_ASCII_DIGITS)


def _strip_invisible_controls(text: str) -> str:
    chars: list[str] = []
    for ch in text:
        if ch in {"\t", "\n", "\r", "\v", "\f"}:
            chars.append(" ")
            continue
        category = unicodedata.category(ch)
        if category == "Cc":
            continue
        if category == "Cf" and ch not in _PRESERVED_FORMAT_CHARS:
            continue
        chars.append(ch)
    return "".join(chars)


def normalize_text(text: str) -> str:
    """NFC-normalize text, strip control/BOM chars, collapse spaces, preserve codes intact."""
    nfc = to_nfc(text)
    cleaned = _strip_invisible_controls(nfc)
    return _WHITESPACE_RE.sub(" ", cleaned).strip()


def normalize_for_search(
    text: str,
    *,
    include_original_bengali_digits: bool = True,
) -> str:
    """Prepare text for Postgres 'simple' FTS + pg_trgm with idempotent Bengali dual tokens."""
    normalized = normalize_text(text)
    if not normalized:
        return ""
    if not include_original_bengali_digits:
        return fold_bengali_numerals(normalized)

    tokens = normalized.split(" ")
    out: list[str] = []
    for idx, token in enumerate(tokens):
        out.append(token)
        if _BENGALI_DIGIT_RE.search(token):
            folded = fold_bengali_numerals(token)
            next_token = tokens[idx + 1] if idx + 1 < len(tokens) else None
            # Emit dual folded token only when not already adjacent — guarantees f(f(x)) == f(x).
            if folded not in {token, next_token}:
                out.append(folded)
    return " ".join(out)


def extract_code_tokens(text: str) -> list[str]:
    """Extract distinct slash/hyphen/underscore alphanumeric identifiers intact."""
    normalized = normalize_text(text)
    seen: set[str] = set()
    codes: list[str] = []
    for match in _CODE_TOKEN_RE.finditer(normalized):
        token = match.group(0)
        if token not in seen:
            seen.add(token)
            codes.append(token)
    return codes
