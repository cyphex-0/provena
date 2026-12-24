from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from provena.ingestion.pdf_worker import PdfPageInspection, inspect_pdf_async
from provena.ingestion.triage import (
    TriageConfig,
    classify_document_type,
    detect_bijoy_or_broken_cmap,
    escalate_dense_table_to_vision,
    triage_page,
)
from tests.unit._pdf_factory import ImageSpec, PageSpec, TextLineSpec, build_synthetic_pdf

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.unit


def _make_inspection(**overrides: object) -> PdfPageInspection:
    defaults: dict[str, object] = {
        "page_number": 1,
        "width_pt": 612.0,
        "height_pt": 792.0,
        "rotation": 0,
        "text": "Clean selectable banking circular text for testing purposes BRPD-14.",
        "char_count": 69,
        "non_ws_char_count": 60,
        "font_names": ("Helvetica",),
        "image_count": 0,
        "image_coverage_ratio": 0.0,
        "path_count": 0,
        "ink_variance": 250.0,
        "ink_non_white_ratio": 0.08,
        "column_layout_score": 0.1,
    }
    defaults.update(overrides)
    return PdfPageInspection(**defaults)  # type: ignore[arg-type]


class TestBlankAndDigital:
    def test_blank_and_whitespace_pages_are_skipped(self) -> None:
        blank = _make_inspection(
            text="",
            char_count=0,
            non_ws_char_count=0,
            image_coverage_ratio=0.0,
            path_count=0,
            ink_variance=0.0,
            ink_non_white_ratio=0.0,
        )
        res = triage_page(blank)
        assert res.extraction_mode == "skipped_blank"
        assert res.triage_reason == "blank"

        ws_only = _make_inspection(
            text="   \n\t  ",
            char_count=7,
            non_ws_char_count=0,
            ink_variance=0.5,
            ink_non_white_ratio=0.001,
        )
        res2 = triage_page(ws_only)
        assert res2.extraction_mode == "skipped_blank"
        assert res2.triage_reason == "blank"

    def test_clean_english_french_and_unicode_bengali_stay_digital(self) -> None:
        eng = _make_inspection(text="Policy Update © 2025 — Rate 9.5% ± 0.5% for BRPD-14.")
        assert triage_page(eng).extraction_mode == "digital"

        french = _make_inspection(text="Résumé financier: crédit à 5° niveau, naïve café.")
        assert triage_page(french).extraction_mode == "digital"

        bangla = _make_inspection(
            text="বাংলাদেশ ব্যাংক সার্কুলার নং ১৪ তারিখ ১৫ মার্চ ২০২৫ ক্ষুদ্র ও মাঝারি উদ্যোক্তা ঋণ।",
            font_names=("NotoSansBengali-Regular",),
            non_ws_char_count=68,
        )
        res = triage_page(bangla)
        assert res.extraction_mode == "digital"
        assert res.triage_reason == "clean_digital"
        assert not res.bijoy_detected


class TestBijoyAndBrokenCMap:
    @pytest.mark.asyncio
    async def test_synthetic_sutonnymj_pdf_routes_to_vision(self, tmp_path: Path) -> None:
        pdf_path = tmp_path / "bijoy.pdf"
        pdf_path.write_bytes(
            build_synthetic_pdf(
                [
                    PageSpec(
                        custom_fonts={"FB": "ABCDEF+SutonnyMJ"},
                        lines=(
                            TextLineSpec(
                                x=48,
                                y=700,
                                text="evsjv‡`k e¨vsK mvKz©jvi bs 14",
                                font_key="FB",
                            ),
                        ),
                    )
                ]
            )
        )
        inspections = await inspect_pdf_async(
            pdf_path, semaphore=asyncio.Semaphore(1), isolation_mode="subprocess"
        )
        res = triage_page(inspections[0])
        assert res.extraction_mode == "vision"
        assert res.triage_reason == "bijoy_broken_cmap"
        assert res.bijoy_detected is True
        assert any("font_signature" in s for s in res.bijoy_signals)

    def test_replacement_char_and_pua_ratios_trigger_broken_cmap(self) -> None:
        fffd_text = "Header " + ("\ufffd" * 10) + " tail text here."
        res_fffd = detect_bijoy_or_broken_cmap(fffd_text, ("Helvetica",))
        assert res_fffd.detected is True
        assert any("replacement_char_ratio" in s for s in res_fffd.signals)

        pua_text = "ABC " + ("\ue010\ue011\ue012" * 5) + " end text."
        res_pua = detect_bijoy_or_broken_cmap(pua_text, ("CustomFont",))
        assert res_pua.detected is True
        assert any("pua_ratio" in s for s in res_pua.signals)

    def test_font_stripped_bijoy_mojibake_triggers_vision(self) -> None:
        text = "evsjv‡`k e¨vsK cÖwZôvb ZvwiL 15/03/2025 †Kvb Kvi‡Y AvBb m¤úwK©Z|"
        res = triage_page(
            _make_inspection(
                text=text,
                font_names=("Helvetica",),
                non_ws_char_count=len(text.replace(" ", "")),
            )
        )
        assert res.extraction_mode == "vision"
        assert res.triage_reason == "bijoy_broken_cmap"

    def test_converter_hook_is_env_gated_and_falls_back_to_vision(self) -> None:
        called = False

        def _stub_hook(_text: str, _signals: tuple[str, ...]) -> str | None:
            nonlocal called
            called = True
            return None

        bijoy_page = _make_inspection(font_names=("SutonnyMJ",), text="evsjv‡`k")

        res_disabled = triage_page(
            bijoy_page,
            config=TriageConfig(
                bijoy_detection_mode="vision_fallback",
                bijoy_converter_hook_enabled=False,
            ),
            converter_hook=_stub_hook,
        )
        assert called is False
        assert res_disabled.extraction_mode == "vision"
        assert res_disabled.converter_hook_invoked is False

        res_enabled = triage_page(
            bijoy_page,
            config=TriageConfig(
                bijoy_detection_mode="converter_hook",
                bijoy_converter_hook_enabled=True,
            ),
            converter_hook=_stub_hook,
        )
        assert called is True
        assert res_enabled.converter_hook_invoked is True
        assert res_enabled.extraction_mode == "vision"
        assert res_enabled.triage_reason == "bijoy_broken_cmap"


class TestVisualRoutingAndEscalation:
    @pytest.mark.asyncio
    async def test_scanned_image_pdf_routes_to_vision(self, tmp_path: Path) -> None:
        pdf_path = tmp_path / "scan.pdf"
        pdf_path.write_bytes(
            build_synthetic_pdf([PageSpec(images=(ImageSpec(x=0, y=0, width=612, height=792),))])
        )
        inspections = await inspect_pdf_async(pdf_path, semaphore=asyncio.Semaphore(1))
        res = triage_page(inspections[0])
        assert res.extraction_mode == "vision"
        assert res.triage_reason == "scanned_image"

    def test_chart_and_multicolumn_route_to_chart_layout(self) -> None:
        chart = _make_inspection(path_count=150, non_ws_char_count=120)
        assert triage_page(chart).triage_reason == "chart_layout"

        multicol = _make_inspection(column_layout_score=0.85, non_ws_char_count=800)
        assert triage_page(multicol).triage_reason == "chart_layout"

    def test_escalate_dense_table_to_vision(self) -> None:
        base = triage_page(_make_inspection())
        escalated = escalate_dense_table_to_vision(
            base, column_count=6, row_count=8, empty_cell_ratio=0.72
        )
        assert escalated.extraction_mode == "vision"
        assert escalated.triage_reason == "dense_table"

        clean = escalate_dense_table_to_vision(
            base, column_count=3, row_count=6, empty_cell_ratio=0.05
        )
        assert clean.extraction_mode == "digital"
        assert clean.triage_reason == "clean_digital"

    def test_classify_document_type(self) -> None:
        dig = triage_page(_make_inspection(page_number=1))
        vis = triage_page(_make_inspection(page_number=2, font_names=("SutonnyMJ",)))
        blk = triage_page(
            _make_inspection(
                page_number=3,
                text="",
                char_count=0,
                non_ws_char_count=0,
                ink_variance=0.0,
                ink_non_white_ratio=0.0,
            )
        )
        assert classify_document_type([dig, blk]) == "digital"
        assert classify_document_type([vis, blk]) == "scanned"
        assert classify_document_type([dig, vis]) == "mixed"


class TestTriageProperties:
    @settings(max_examples=80, deadline=None)
    @given(
        words=st.lists(
            st.text(
                alphabet="abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.-,%©®°±",
                min_size=2,
                max_size=12,
            ),
            min_size=5,
            max_size=40,
        )
    )
    def test_clean_ascii_prose_never_triggers_bijoy(self, words: list[str]) -> None:
        text = " ".join(words)
        res = detect_bijoy_or_broken_cmap(text, ("Helvetica", "DejaVuSans"))
        assert res.detected is False

    @settings(max_examples=50, deadline=None)
    @given(
        base_len=st.integers(min_value=20, max_value=120),
        bad_count=st.integers(min_value=0, max_value=15),
    )
    def test_replacement_char_ratio_monotonically_triggers(
        self, base_len: int, bad_count: int
    ) -> None:
        text = ("a" * base_len) + ("\ufffd" * bad_count)
        ratio = bad_count / len(text)
        res = detect_bijoy_or_broken_cmap(text, ("Helvetica",))
        if ratio >= 0.02 or (bad_count >= 3 and ratio >= 0.01):
            assert res.detected is True
        else:
            assert res.detected is False
