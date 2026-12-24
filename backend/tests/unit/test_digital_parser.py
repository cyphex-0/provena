from __future__ import annotations

import asyncio
import io
from typing import TYPE_CHECKING

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from PIL import Image, ImageDraw, ImageFilter

from provena.ingestion.digital_parser import (
    format_markdown_table,
    parse_csv_bytes,
    parse_digital_pdf_pages,
    parse_text_bytes,
    preprocess_image_bytes,
)
from tests.unit._pdf_factory import PageSpec, TableSpec, TextLineSpec, build_synthetic_pdf

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.unit


def _make_sharp_text_image(width: int = 800, height: int = 600) -> Image.Image:
    img = Image.new("RGB", (width, height), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    for y in range(40, height - 40, 28):
        for x in range(40, width - 80, 60):
            draw.rectangle((x, y, x + 38, y + 14), fill=(10, 10, 10))
            draw.line((x, y + 20, x + 46, y + 20), fill=(0, 0, 0), width=2)
    return img


class TestDigitalPdfParser:
    @pytest.mark.asyncio
    async def test_extracts_table_and_interleaved_prose(self, tmp_path: Path) -> None:
        pdf_path = tmp_path / "mixed_digital.pdf"
        pdf_path.write_bytes(
            build_synthetic_pdf(
                [
                    PageSpec(
                        lines=(
                            TextLineSpec(x=50, y=735, text="SME Rate Schedule"),
                            TextLineSpec(x=50, y=560, text="Effective under BRPD-14."),
                        ),
                        tables=(
                            TableSpec(
                                x=50,
                                top_y=700,
                                col_widths=(160, 110, 110),
                                row_height=24,
                                rows=(
                                    ("Product", "Tenor", "Rate"),
                                    ("Working Capital", "12m", "9.5%"),
                                    ("Term Loan", "36m", "10.25%"),
                                ),
                            ),
                        ),
                    )
                ]
            )
        )
        pages = await parse_digital_pdf_pages(
            pdf_path, pages=[1], semaphore=asyncio.Semaphore(1), isolation_mode="subprocess"
        )
        assert len(pages) == 1
        md = pages[0].markdown_content
        assert "SME Rate Schedule" in md
        assert "| Product | Tenor | Rate |" in md
        assert "| Working Capital | 12m | 9.5% |" in md
        assert "Effective under BRPD-14." in md
        assert md.index("SME Rate Schedule") < md.index("| Product |")
        assert md.index("| Term Loan |") < md.index("Effective under BRPD-14.")
        assert pages[0].has_tables is True
        assert len(pages[0].tables) == 1


class TestCsvAndTextParsers:
    @pytest.mark.asyncio
    async def test_csv_with_utf8_bom_bengali_and_header_repeat(self) -> None:
        rows = ["কোড,বিভাগ,সুদের হার"] + [f"BRPD-{i},ক্ষুদ্র ও মাঝারি,{8 + (i % 4)}%" for i in range(1, 26)]
        raw = ("\ufeff" + "\n".join(rows) + "\n").encode("utf-8")

        result = await parse_csv_bytes(raw)
        assert result.has_bom is True
        assert result.encoding == "utf-8-sig"
        assert result.column_count == 3
        assert result.row_count == 25
        assert result.header_repeat_required is True
        assert result.extraction_mode == "text_direct"
        assert result.table_group_id == "tbl_csv_1"
        assert "| কোড | বিভাগ | সুদের হার |" in result.markdown_content
        assert "BRPD-1" in result.markdown_content

    @pytest.mark.asyncio
    async def test_csv_semicolon_delimiter_and_pipe_escaping(self) -> None:
        raw = b"Code;Description\nERR_409;Conflict | retry\n"
        result = await parse_csv_bytes(raw)
        assert result.column_count == 2
        assert r"Conflict \| retry" in result.markdown_content

    @pytest.mark.asyncio
    async def test_md_and_txt_utf8_bom_preserve_codes_and_zwj(self) -> None:
        raw = ("\ufeff# Notice\r\nCode: ERR_409_IDEMPOTENCY\r\nর\u200d্যাংকিং\r\n").encode("utf-8")
        result = await parse_text_bytes(raw)
        assert result.has_bom is True
        assert "\r" not in result.markdown_content
        assert "ERR_409_IDEMPOTENCY" in result.markdown_content
        assert "র\u200d্যাংকিং" in result.markdown_content
        assert result.extraction_mode == "text_direct"


class TestImagePreprocess:
    @pytest.mark.asyncio
    async def test_exif_transpose_rgba_white_composite_and_downscale(self) -> None:
        img = Image.new("RGBA", (3000, 1800), (255, 255, 255, 0))
        draw = ImageDraw.Draw(img)
        draw.rectangle((100, 100, 500, 500), fill=(0, 0, 0, 255))

        buf = io.BytesIO()
        exif = Image.Exif()
        exif[0x0112] = 6  # Rotate 90 CW on display
        img.save(buf, format="PNG", exif=exif.tobytes())

        res = await preprocess_image_bytes(buf.getvalue(), max_dim_px=1600)
        assert res.exif_transposed is True
        assert res.mime_type == "image/png"
        assert max(res.width, res.height) == 1600
        # Transposed portrait dimensions (1800x3000 -> 960x1600).
        assert res.height == 1600
        assert res.width == 960
        with Image.open(io.BytesIO(res.image_bytes)) as out_img:
            assert out_img.mode == "RGB"
            # Transparent corner composited cleanly onto white, not black.
            assert out_img.getpixel((10, 10)) == (255, 255, 255)

    @pytest.mark.asyncio
    async def test_sharp_vs_blurry_heuristic(self) -> None:
        sharp_img = _make_sharp_text_image()
        blurry_img = sharp_img.filter(ImageFilter.GaussianBlur(radius=8))

        sharp_buf = io.BytesIO()
        sharp_img.save(sharp_buf, format="PNG")
        blurry_buf = io.BytesIO()
        blurry_img.save(blurry_buf, format="PNG")

        sharp_res = await preprocess_image_bytes(sharp_buf.getvalue(), max_dim_px=1600)
        blurry_res = await preprocess_image_bytes(blurry_buf.getvalue(), max_dim_px=1600)

        assert sharp_res.is_blurry is False
        assert blurry_res.is_blurry is True
        assert sharp_res.blur_score > blurry_res.blur_score
        assert sharp_res.laplacian_variance > blurry_res.laplacian_variance


class TestMarkdownTableProperties:
    @settings(max_examples=80, deadline=None)
    @given(
        cols=st.integers(min_value=1, max_value=6),
        data=st.data(),
    )
    def test_format_markdown_table_preserves_dimensions_and_escapes_pipes(
        self, cols: int, data: st.DataObject
    ) -> None:
        cell_st = st.text(
            alphabet="abc123 বাংলা|-\n",
            min_size=0,
            max_size=14,
        )
        headers = data.draw(st.lists(cell_st, min_size=cols, max_size=cols))
        rows = data.draw(
            st.lists(
                st.lists(cell_st, min_size=0, max_size=cols),
                min_size=1,
                max_size=8,
            )
        )
        md = format_markdown_table(headers, rows)
        lines = md.splitlines()
        assert len(lines) == 2 + len(rows)
        for line in lines:
            assert line.startswith("| ")
            assert line.endswith(" |")
            # Replace escaped pipes before counting column delimiters.
            unescaped_pipes = line.replace(r"\|", "").count("|")
            assert unescaped_pipes == cols + 1
