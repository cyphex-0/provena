from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from provena.ingestion.pdf_worker import PdfPageInspection

ExtractionMode = Literal["digital", "vision", "skipped_blank"]
TriageReason = Literal[
    "clean_digital",
    "scanned_image",
    "dense_table",
    "chart_layout",
    "bijoy_broken_cmap",
    "blank",
]
BijoyDetectionMode = Literal["vision_fallback", "converter_hook"]
type BijoyConverterHook = Callable[[str, tuple[str, ...]], str | None]

# Blank-page thresholds (pure Pillow 0..255 grayscale stats).
BLANK_INK_VARIANCE_THRESHOLD = 12.0
BLANK_NON_WHITE_RATIO_THRESHOLD = 0.005
BLANK_MAX_IMAGE_COVERAGE = 0.02
BLANK_MAX_PATH_COUNT = 3

# Legacy Bengali ANSI / broken-CMap detection thresholds.
REPLACEMENT_CHAR_RATIO_THRESHOLD = 0.02
REPLACEMENT_CHAR_MIN_COUNT = 3
REPLACEMENT_CHAR_LOW_RATIO_THRESHOLD = 0.01
PUA_RATIO_THRESHOLD = 0.05
CONTROL_GLYPH_RATIO_THRESHOLD = 0.05
BIJOY_SYMBOL_RATIO_THRESHOLD = 0.06
BIJOY_MIN_MOJIBAKE_CHARS = 20
BIJOY_MAX_UNICODE_BENGALI_RATIO = 0.02
BIJOY_MIN_ASCII_ALPHA_RATIO = 0.30
BIJOY_MIN_MARKER_HITS = 2

# Scanned / chart / multi-column routing thresholds.
SCANNED_HIGH_IMG_COVERAGE = 0.45
SCANNED_HIGH_IMG_MAX_CHARS = 80
SCANNED_LOW_CHAR_MAX = 25
SCANNED_LOW_CHAR_IMG_COVERAGE = 0.15
SCANNED_LOW_CHAR_INK_RATIO = 0.03
SCANNED_FULL_IMG_COVERAGE = 0.75
SCANNED_FULL_IMG_MAX_CHARS = 250
CHART_MIN_PATH_COUNT = 120
CHART_PATH_MAX_CHARS = 500
CHART_IMG_COVERAGE = 0.30
CHART_IMG_MAX_CHARS = 400
MULTICOL_SCORE_THRESHOLD = 0.70

# Dense-table post-pdfplumber escalation thresholds.
DENSE_TABLE_MAX_COLUMNS = 12
DENSE_TABLE_MIN_COLS_SPARSE = 4
DENSE_TABLE_MIN_ROWS_SPARSE = 6
DENSE_TABLE_EMPTY_CELL_RATIO = 0.65

_SUBSET_PREFIX_RE = re.compile(r"^[A-Z]{6}\+")

# Curated legacy ANSI Bengali font signatures (excludes Unicode Bengali fonts
# like NotoSansBengali, SolaimanLipi, Kalpurush, Vrinda, NirmalaUI, LohitBengali).
_LEGACY_BIJOY_FONT_SIGNATURES: tuple[str, ...] = (
    "sutonny",
    "bijoy",
    "tonny",
    "boishakhi",
    "boshonto",
    "kongsho",
    "rupsha",
    "sulekha",
    "chhaya",
    "chandrabati",
    "adarshalipi",
)

# High-weight non-prose symbols characteristic of Bijoy/SutonnyMJ byte mapping
# (excludes European accented vowels and common prose symbols).
_BIJOY_MARKER_CHARS: frozenset[str] = frozenset(
    "†‡ˆ‰Š¨ª«¬¯²³´µ¶·¸¹º»¼½¾¿×÷"  # noqa: RUF001
)

_BIJOY_MARKER_SEQUENCES: tuple[str, ...] = (
    "evsjv",
    "e¨vsK",
    "mvKz©jvi",
    "cÖwZ",
    "cÖ",
    "‡Kvb",
    "‡K",
    "†Z",
    "†h",
    "wK",
    "GKB",
    "ZvwiL",
    "m¤ú",
    "AvBb",
)


@dataclass(frozen=True)
class TriageConfig:
    """Runtime toggles for Bijoy detection and routing (mirrors core.config.Settings)."""

    bijoy_detection_mode: BijoyDetectionMode = "vision_fallback"
    bijoy_converter_hook_enabled: bool = False


@dataclass(frozen=True)
class BijoyDetectionResult:
    """Output of legacy Bengali ANSI/Bijoy & broken-CMap inspection."""

    detected: bool
    signals: tuple[str, ...]


@dataclass(frozen=True)
class PageTriageResult:
    """Per-page classification result feeding digital parsing or Vision routing."""

    page_number: int
    extraction_mode: ExtractionMode
    triage_reason: TriageReason
    bijoy_detected: bool = False
    bijoy_signals: tuple[str, ...] = ()
    converter_hook_invoked: bool = False
    notes: str = ""


def _strip_subset_prefix(font_name: str) -> str:
    return _SUBSET_PREFIX_RE.sub("", font_name.strip())


_PUA_BMP_START = 0xE000
_PUA_BMP_END = 0xF8FF
_PUA_PLANE15_START = 0xF0000
_PUA_PLANE15_END = 0xFFFFD
_PUA_PLANE16_START = 0x100000
_PUA_PLANE16_END = 0x10FFFD
_BENGALI_UNICODE_START = 0x0980
_BENGALI_UNICODE_END = 0x09FF


def _is_pua_codepoint(code: int) -> bool:
    return (
        _PUA_BMP_START <= code <= _PUA_BMP_END
        or _PUA_PLANE15_START <= code <= _PUA_PLANE15_END
        or _PUA_PLANE16_START <= code <= _PUA_PLANE16_END
    )


def _is_bengali_unicode(code: int) -> bool:
    return _BENGALI_UNICODE_START <= code <= _BENGALI_UNICODE_END


def _detect_bijoy_text_signals(text: str) -> list[str]:
    non_ws = [ch for ch in text if not ch.isspace()]
    total = len(non_ws)
    if total == 0:
        return []
    signals: list[str] = []

    fffd_count = sum(1 for ch in non_ws if ch == "\ufffd")
    fffd_ratio = fffd_count / total
    if fffd_ratio >= REPLACEMENT_CHAR_RATIO_THRESHOLD or (
        fffd_count >= REPLACEMENT_CHAR_MIN_COUNT
        and fffd_ratio >= REPLACEMENT_CHAR_LOW_RATIO_THRESHOLD
    ):
        signals.append(f"replacement_char_ratio:{fffd_ratio:.4f}")

    pua_ratio = sum(1 for ch in non_ws if _is_pua_codepoint(ord(ch))) / total
    if pua_ratio >= PUA_RATIO_THRESHOLD:
        signals.append(f"pua_ratio:{pua_ratio:.4f}")

    ctrl_ratio = sum(1 for ch in text if ord(ch) < 32 and ch not in "\t\n\r") / total  # noqa: PLR2004
    if ctrl_ratio >= CONTROL_GLYPH_RATIO_THRESHOLD:
        signals.append(f"control_glyph_ratio:{ctrl_ratio:.4f}")

    # Rule C: Font-stripped Bijoy ANSI mojibake heuristic.
    bn_ratio = sum(1 for ch in non_ws if _is_bengali_unicode(ord(ch))) / total
    if total >= BIJOY_MIN_MOJIBAKE_CHARS and bn_ratio < BIJOY_MAX_UNICODE_BENGALI_RATIO:
        symbol_ratio = sum(1 for ch in non_ws if ch in _BIJOY_MARKER_CHARS) / total
        if symbol_ratio >= BIJOY_SYMBOL_RATIO_THRESHOLD:
            signals.append(f"bijoy_symbol_ratio:{symbol_ratio:.4f}")
        ascii_alpha_ratio = sum(1 for ch in non_ws if ch.isascii() and ch.isalpha()) / total
        if ascii_alpha_ratio >= BIJOY_MIN_ASCII_ALPHA_RATIO:
            marker_hits = [seq for seq in _BIJOY_MARKER_SEQUENCES if seq in text]
            if len(marker_hits) >= BIJOY_MIN_MARKER_HITS:
                signals.append(f"bijoy_markers:{len(marker_hits)}")
    return signals


def detect_bijoy_or_broken_cmap(
    text: str,
    font_names: Sequence[str],
) -> BijoyDetectionResult:
    """Detect legacy ANSI/Bijoy encodings, PUA/U+FFFD broken CMaps, and mojibake."""
    signals: list[str] = []

    # Rule A: Embedded font descriptor match.
    for raw_font in font_names:
        cleaned = _strip_subset_prefix(raw_font)
        lowered = cleaned.lower()
        for sig in _LEGACY_BIJOY_FONT_SIGNATURES:
            if sig in lowered:
                signals.append(f"font_signature:{cleaned}")
                break

    signals.extend(_detect_bijoy_text_signals(text))
    return BijoyDetectionResult(detected=bool(signals), signals=tuple(signals))


def triage_page(
    inspection: PdfPageInspection,
    *,
    config: TriageConfig | None = None,
    converter_hook: BijoyConverterHook | None = None,
) -> PageTriageResult:
    """Classify a single PDF page into ``skipped_blank``, ``digital``, or ``vision``."""
    cfg = config or TriageConfig()

    # 1. Blank page check.
    if (
        inspection.non_ws_char_count == 0
        and inspection.image_coverage_ratio < BLANK_MAX_IMAGE_COVERAGE
        and inspection.path_count < BLANK_MAX_PATH_COUNT
        and inspection.ink_variance < BLANK_INK_VARIANCE_THRESHOLD
        and inspection.ink_non_white_ratio < BLANK_NON_WHITE_RATIO_THRESHOLD
    ):
        return PageTriageResult(
            page_number=inspection.page_number,
            extraction_mode="skipped_blank",
            triage_reason="blank",
            notes="Near-zero ink variance and empty text.",
        )

    # 2. Legacy Bengali ANSI/Bijoy & broken-CMap check (never indexed as mojibake).
    bijoy = detect_bijoy_or_broken_cmap(inspection.text, inspection.font_names)
    if bijoy.detected:
        hook_invoked = False
        if (
            cfg.bijoy_converter_hook_enabled
            and cfg.bijoy_detection_mode == "converter_hook"
            and converter_hook is not None
        ):
            hook_invoked = True
            # Extension point stub: return value is intentionally ignored unless future
            # benchmarking opts in; safe fallback always routes to Vision.
            _ = converter_hook(inspection.text, bijoy.signals)
        return PageTriageResult(
            page_number=inspection.page_number,
            extraction_mode="vision",
            triage_reason="bijoy_broken_cmap",
            bijoy_detected=True,
            bijoy_signals=bijoy.signals,
            converter_hook_invoked=hook_invoked,
            notes="Legacy ANSI/Bijoy font or broken ToUnicode CMap detected; routed to Vision.",
        )

    # 3. Scanned image-only / low-text-high-image check.
    if (
        (
            inspection.image_coverage_ratio >= SCANNED_HIGH_IMG_COVERAGE
            and inspection.non_ws_char_count < SCANNED_HIGH_IMG_MAX_CHARS
        )
        or (
            inspection.non_ws_char_count < SCANNED_LOW_CHAR_MAX
            and (
                inspection.image_coverage_ratio >= SCANNED_LOW_CHAR_IMG_COVERAGE
                or inspection.ink_non_white_ratio >= SCANNED_LOW_CHAR_INK_RATIO
            )
        )
        or (
            inspection.image_coverage_ratio >= SCANNED_FULL_IMG_COVERAGE
            and inspection.non_ws_char_count < SCANNED_FULL_IMG_MAX_CHARS
        )
    ):
        return PageTriageResult(
            page_number=inspection.page_number,
            extraction_mode="vision",
            triage_reason="scanned_image",
            notes="Image-dominated or low-text scanned page routed to Vision.",
        )

    # 4. Chart / diagram / dense multi-column visual layout check.
    if (
        (
            inspection.path_count >= CHART_MIN_PATH_COUNT
            and inspection.non_ws_char_count < CHART_PATH_MAX_CHARS
        )
        or (
            inspection.image_coverage_ratio >= CHART_IMG_COVERAGE
            and inspection.non_ws_char_count < CHART_IMG_MAX_CHARS
        )
        or inspection.column_layout_score >= MULTICOL_SCORE_THRESHOLD
    ):
        return PageTriageResult(
            page_number=inspection.page_number,
            extraction_mode="vision",
            triage_reason="chart_layout",
            notes="Chart, vector diagram, or dense multi-column layout routed to Vision.",
        )

    # 5. Clean selectable digital text.
    return PageTriageResult(
        page_number=inspection.page_number,
        extraction_mode="digital",
        triage_reason="clean_digital",
        notes="Clean selectable digital text.",
    )


def triage_pages(
    inspections: Sequence[PdfPageInspection],
    *,
    config: TriageConfig | None = None,
    converter_hook: BijoyConverterHook | None = None,
) -> list[PageTriageResult]:
    """Classify a sequence of inspected PDF pages preserving page order."""
    return [triage_page(item, config=config, converter_hook=converter_hook) for item in inspections]


def escalate_dense_table_to_vision(
    triage: PageTriageResult,
    *,
    column_count: int,
    row_count: int,
    empty_cell_ratio: float,
) -> PageTriageResult:
    """Upgrade a digital page to ``vision`` / ``dense_table`` if extracted table is degenerate."""
    if triage.extraction_mode != "digital":
        return triage
    too_wide = column_count > DENSE_TABLE_MAX_COLUMNS
    too_sparse = (
        column_count >= DENSE_TABLE_MIN_COLS_SPARSE
        and row_count >= DENSE_TABLE_MIN_ROWS_SPARSE
        and empty_cell_ratio > DENSE_TABLE_EMPTY_CELL_RATIO
    )
    if too_wide or too_sparse:
        return PageTriageResult(
            page_number=triage.page_number,
            extraction_mode="vision",
            triage_reason="dense_table",
            bijoy_detected=triage.bijoy_detected,
            bijoy_signals=triage.bijoy_signals,
            converter_hook_invoked=triage.converter_hook_invoked,
            notes=(
                f"Degenerate digital table ({row_count}x{column_count}, "
                f"empty={empty_cell_ratio:.2f}) escalated to Vision."
            ),
        )
    return triage


def classify_document_type(
    results: Sequence[PageTriageResult],
) -> Literal["digital", "scanned", "mixed"]:
    """Derive document-level ``doc_type`` across non-blank triaged pages."""
    modes = {r.extraction_mode for r in results if r.extraction_mode != "skipped_blank"}
    if modes == {"vision"}:
        return "scanned"
    if modes == {"digital", "vision"}:
        return "mixed"
    return "digital"
