from __future__ import annotations

import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st

from provena.core.normalization import (
    extract_code_tokens,
    fold_bengali_numerals,
    normalize_for_search,
    normalize_text,
    to_nfc,
)

BENGALI_DIGITS = "০১২৩৪৫৬৭৮৯"


@pytest.mark.unit
def test_normalization_preserves_codes_and_bengali_dual_tokens() -> None:
    assert normalize_text("BRPD-14  ERR_409_IDEMPOTENCY\tSection 12B  2025/04") == (
        "BRPD-14 ERR_409_IDEMPOTENCY Section 12B 2025/04"
    )
    assert normalize_for_search("বাংলাদেশ ব্যাংক ২০২৫") == "বাংলাদেশ ব্যাংক ২০২৫ 2025"
    assert normalize_for_search("BRPD-১৪") == "BRPD-১৪ BRPD-14"
    assert normalize_for_search("বাংলা\ufeffদেশ\u00ad") == "বাংলাদেশ"

    # Preserve Bengali ZWJ/ZWNJ inside words.
    zwj_word = "র\u200d্যাব"
    assert zwj_word in normalize_for_search(zwj_word)

    codes = extract_code_tokens("See BRPD-14, ERR_409_IDEMPOTENCY, and circular 2025/04.")
    assert "BRPD-14" in codes
    assert "ERR_409_IDEMPOTENCY" in codes
    assert "2025/04" in codes


@pytest.mark.unit
@settings(deadline=None, max_examples=200)
@given(st.text(max_size=120))
@example("")
@example("বাংলাদেশ ব্যাংক ২০২৫")
@example("২০২৫ ২০২৫")
@example("২০২৫ 2025")
@example("BRPD-১৪ ERR_409_IDEMPOTENCY")
@example("e\u0301")
def test_property_nfc_and_search_normalization_are_idempotent(text: str) -> None:
    nfc = to_nfc(text)
    assert to_nfc(nfc) == nfc

    folded = fold_bengali_numerals(text)
    assert fold_bengali_numerals(folded) == folded
    assert not any(ch in BENGALI_DIGITS for ch in folded)

    norm_once = normalize_for_search(text)
    norm_twice = normalize_for_search(norm_once)
    assert norm_twice == norm_once
    assert to_nfc(norm_once) == norm_once


@pytest.mark.unit
@settings(deadline=None, max_examples=150)
@given(
    prefix=st.text(
        alphabet=st.characters(whitelist_categories=("Lu",)),
        min_size=2,
        max_size=6,
    ),
    sep=st.sampled_from(["-", "_", "/"]),
    num=st.integers(min_value=1, max_value=9999),
)
def test_property_code_tokens_survive_normalization(prefix: str, sep: str, num: int) -> None:
    code = f"{prefix}{sep}{num}"
    normalized = normalize_for_search(f"Clause {code} applies")
    assert to_nfc(code) in normalized.split()
