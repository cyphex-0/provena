from __future__ import annotations

import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st

from provena.core.errors import ProvenaValidationError
from provena.core.text_validation import (
    INVALID_PROMPT_MESSAGE,
    has_meaningful_content,
    validate_prompt_text,
)


@pytest.mark.unit
@pytest.mark.parametrize(
    "valid_prompt",
    [
        "বাংলাদেশ ব্যাংকের নীতিমালা কী?",
        "১২৩৪",
        "BRPD-14 অনুযায়ী সুদের হার কত?",
        "What is the SLA cap in Section 12B?",
        "ERR_409_IDEMPOTENCY",
    ],
)
def test_accepts_bengali_english_and_mixed_prompts(valid_prompt: str) -> None:
    assert has_meaningful_content(valid_prompt) is True
    assert validate_prompt_text(f"  {valid_prompt}  ") == valid_prompt


@pytest.mark.unit
@pytest.mark.parametrize(
    "invalid_prompt",
    [
        "",
        "   \t\n  ",
        "??!!!",
        "...",
        "---",
        "ািু",
        "😀🔥",
    ],
)
def test_rejects_empty_whitespace_punctuation_and_mark_only_prompts(
    invalid_prompt: str,
) -> None:
    assert has_meaningful_content(invalid_prompt) is False
    with pytest.raises(ProvenaValidationError) as exc_info:
        validate_prompt_text(invalid_prompt)
    assert exc_info.value.message == INVALID_PROMPT_MESSAGE


@pytest.mark.unit
def test_max_chars_bounds_enforced() -> None:
    with pytest.raises(ValueError, match="positive"):
        validate_prompt_text("hello", max_chars=0)
    with pytest.raises(ValueError, match="positive"):
        validate_prompt_text("hello", max_chars=-5)
    with pytest.raises(ProvenaValidationError):
        validate_prompt_text("a" * 11, max_chars=10)
    assert validate_prompt_text("a" * 10, max_chars=10) == "a" * 10


@pytest.mark.unit
@settings(deadline=None, max_examples=150)
@given(
    word=st.text(
        alphabet=st.characters(
            whitelist_categories=("Ll", "Lu", "Lo", "Nd"),
            min_codepoint=0x0030,
            max_codepoint=0x09EF,
        ),
        min_size=1,
        max_size=12,
    ),
    pad=st.text(alphabet=" ?!.,;:\t\n", max_size=5),
)
@example(word="বাংলা", pad="?")
@example(word="২০২৫", pad=" ")
@example(word="A1", pad="!!!")
def test_property_accepts_unicode_letters_or_digits(word: str, pad: str) -> None:
    assert has_meaningful_content(f"{pad}{word}{pad}") is True


@pytest.mark.unit
@settings(deadline=None, max_examples=150)
@given(
    junk=st.text(
        alphabet=st.characters(
            whitelist_categories=("Zs", "Po", "Ps", "Pe", "Pd", "Pc", "So", "Mn", "Mc"),
            max_codepoint=0x2700,
        ),
        max_size=25,
    )
)
@example(junk="")
@example(junk="??!!!")
@example(junk="ািু")
def test_property_rejects_strings_without_letters_or_numbers(junk: str) -> None:
    assert has_meaningful_content(junk) is False
    with pytest.raises(ProvenaValidationError):
        validate_prompt_text(junk)
