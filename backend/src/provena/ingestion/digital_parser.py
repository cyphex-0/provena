from __future__ import annotations

import asyncio
import codecs
import csv
import io
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from charset_normalizer import from_bytes
from PIL import Image, ImageFilter, ImageOps, ImageStat

from provena.core.normalization import to_nfc
from provena.ingestion.pdf_worker import (
    PdfIsolationMode,
    PdfPageTables,
    extract_tables_async,
)

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

DEFAULT_CSV_HEADER_REPEAT_THRESHOLD = 20
DEFAULT_VISION_MAX_IMAGE_DIM_PX = 1600
DEFAULT_BLUR_LAPLACIAN_THRESHOLD = 100.0
_BLUR_ANALYSIS_MAX_DIM_PX = 1024
_LAPLACIAN_SIGMOID_MIDPOINT = 250.0
_ALLOWED_CSV_DELIMITERS: tuple[str, ...] = (",", ";", "\t")
_WHITESPACE_RUN_RE = re.compile(r"[ \t]+")
_EXIF_ORIENTATION_TAG = 0x0112


@dataclass(frozen=True)
class ParsedTable:
    """Normalized table extracted from one digital PDF page."""

    page_number: int
    table_index: int
    bbox: tuple[float, float, float, float]
    headers: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]
    column_count: int
    has_explicit_borders: bool
    empty_cell_ratio: float
    markdown: str


@dataclass(frozen=True)
class ParsedDigitalPage:
    """Un-stitched per-page digital extraction result."""

    page_number: int
    markdown_content: str
    tables: tuple[ParsedTable, ...]
    has_tables: bool
    extraction_mode: Literal["digital"] = "digital"
    plumber_font_names: tuple[str, ...] = ()


@dataclass(frozen=True)
class ParsedCsvResult:
    """Clean Markdown table + header-repeat metadata parsed from a CSV file."""

    markdown_content: str
    headers: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]
    row_count: int
    column_count: int
    encoding: str
    has_bom: bool
    header_repeat_required: bool
    table_group_id: str
    extraction_mode: Literal["text_direct"] = "text_direct"


@dataclass(frozen=True)
class ParsedTextResult:
    """Decoded Markdown or plain-text document payload."""

    markdown_content: str
    encoding: str
    has_bom: bool
    line_count: int
    extraction_mode: Literal["text_direct"] = "text_direct"


@dataclass(frozen=True)
class PreprocessedImageResult:
    """Normalized, resized image bytes plus pure-Pillow blur heuristic scores."""

    image_bytes: bytes
    mime_type: str
    width: int
    height: int
    original_width: int
    original_height: int
    exif_transposed: bool
    laplacian_variance: float
    edge_mean: float
    blur_score: float
    is_blurry: bool


def _escape_markdown_cell(value: str) -> str:
    normalized = to_nfc(value).replace("\r\n", "\n").replace("\r", "\n")
    normalized = _WHITESPACE_RUN_RE.sub(" ", normalized).strip()
    normalized = normalized.replace("\n", "<br>")
    return normalized.replace("|", r"\|")


def format_markdown_table(
    headers: Sequence[str],
    rows: Sequence[Sequence[str]],
) -> str:
    """Format rectangular or ragged cells into a valid GFM Markdown table."""
    col_count = max(
        len(headers),
        max((len(r) for r in rows), default=0),
    )
    if col_count == 0:
        return ""

    def _pad(row: Sequence[str]) -> list[str]:
        cells = [_escape_markdown_cell(c) for c in row]
        if len(cells) < col_count:
            cells.extend([""] * (col_count - len(cells)))
        return cells

    header_line = "| " + " | ".join(_pad(headers)) + " |"
    sep_line = "| " + " | ".join("---" for _ in range(col_count)) + " |"
    body_lines = ["| " + " | ".join(_pad(r)) + " |" for r in rows]
    return "\n".join([header_line, sep_line, *body_lines])


def _assemble_digital_page(raw: PdfPageTables) -> ParsedDigitalPage:
    elements: list[tuple[float, int, str]] = []
    parsed_tables: list[ParsedTable] = []

    for tbl in raw.tables:
        if not tbl.rows:
            continue
        headers = tbl.rows[0]
        data_rows = tbl.rows[1:]
        md_table = format_markdown_table(headers, data_rows)
        parsed_tables.append(
            ParsedTable(
                page_number=raw.page_number,
                table_index=tbl.table_index,
                bbox=tbl.bbox,
                headers=headers,
                rows=data_rows,
                column_count=tbl.column_count,
                has_explicit_borders=tbl.has_explicit_borders,
                empty_cell_ratio=tbl.empty_cell_ratio,
                markdown=md_table,
            )
        )
        elements.append((tbl.bbox[1], tbl.table_index, md_table))

    for idx, block in enumerate(raw.text_blocks):
        cleaned = to_nfc(block.text).strip()
        if cleaned:
            elements.append((block.top, 10_000 + idx, cleaned))

    elements.sort(key=lambda item: (item[0], item[1]))
    markdown_content = "\n\n".join(item[2] for item in elements)
    return ParsedDigitalPage(
        page_number=raw.page_number,
        markdown_content=markdown_content,
        tables=tuple(parsed_tables),
        has_tables=bool(parsed_tables),
        plumber_font_names=raw.plumber_font_names,
    )


async def parse_digital_pdf_pages(  # noqa: PLR0913
    pdf_path: Path,
    *,
    pages: Sequence[int],
    semaphore: asyncio.Semaphore,
    isolation_mode: PdfIsolationMode = "subprocess",
    batch_size: int = 10,
    timeout_seconds: float = 60.0,
) -> list[ParsedDigitalPage]:
    """Extract digital prose and GFM tables in bounded batches via ``pdf_worker``."""
    if batch_size < 1:
        msg = "batch_size must be >= 1."
        raise ValueError(msg)
    ordered_pages = sorted(set(pages))
    if not ordered_pages:
        return []

    results: list[ParsedDigitalPage] = []
    for start in range(0, len(ordered_pages), batch_size):
        batch = ordered_pages[start : start + batch_size]
        raw_pages = await extract_tables_async(
            pdf_path,
            pages=batch,
            semaphore=semaphore,
            isolation_mode=isolation_mode,
            timeout_seconds=timeout_seconds,
        )
        results.extend(_assemble_digital_page(raw) for raw in raw_pages)
    return results


def _decode_bytes_with_bom(raw: bytes) -> tuple[str, str, bool]:
    """Decode text preferring strict UTF-8 / UTF-8-BOM before charset-normalizer fallback."""
    has_bom = raw.startswith(codecs.BOM_UTF8)
    try:
        text = raw.decode("utf-8-sig", errors="strict")
    except UnicodeDecodeError:
        best = from_bytes(raw).best()
        if best is None:
            return raw.decode("utf-8", errors="replace"), "utf-8", False
        return str(best), (best.encoding or "unknown"), False
    return text, ("utf-8-sig" if has_bom else "utf-8"), has_bom


def _detect_csv_delimiter(sample: str) -> str:
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters="".join(_ALLOWED_CSV_DELIMITERS))
    except csv.Error:
        return ","
    return dialect.delimiter if dialect.delimiter in _ALLOWED_CSV_DELIMITERS else ","


def _parse_csv_sync(
    raw: bytes,
    *,
    header_repeat_threshold: int = DEFAULT_CSV_HEADER_REPEAT_THRESHOLD,
) -> ParsedCsvResult:
    decoded, encoding, has_bom = _decode_bytes_with_bom(raw)
    normalized = to_nfc(decoded).replace("\r\n", "\n").replace("\r", "\n")
    delimiter = _detect_csv_delimiter(normalized[:4096])

    reader = csv.reader(io.StringIO(normalized), delimiter=delimiter)
    all_rows = [
        tuple(cell.strip() for cell in row) for row in reader if any(c.strip() for c in row)
    ]
    if not all_rows:
        return ParsedCsvResult(
            markdown_content="",
            headers=(),
            rows=(),
            row_count=0,
            column_count=0,
            encoding=encoding,
            has_bom=has_bom,
            header_repeat_required=False,
            table_group_id="tbl_csv_1",
        )

    col_count = max(len(r) for r in all_rows)
    padded = [r + ("",) * (col_count - len(r)) for r in all_rows]
    headers = padded[0]
    data_rows = tuple(padded[1:])
    markdown = format_markdown_table(headers, data_rows)
    return ParsedCsvResult(
        markdown_content=markdown,
        headers=headers,
        rows=data_rows,
        row_count=len(data_rows),
        column_count=col_count,
        encoding=encoding,
        has_bom=has_bom,
        header_repeat_required=len(data_rows) > header_repeat_threshold,
        table_group_id="tbl_csv_1",
    )


async def parse_csv_bytes(
    raw: bytes,
    *,
    header_repeat_threshold: int = DEFAULT_CSV_HEADER_REPEAT_THRESHOLD,
) -> ParsedCsvResult:
    """Decode and convert CSV bytes to a Markdown table off the event loop."""
    return await asyncio.to_thread(
        _parse_csv_sync,
        raw,
        header_repeat_threshold=header_repeat_threshold,
    )


async def parse_csv_file(
    csv_path: Path,
    *,
    header_repeat_threshold: int = DEFAULT_CSV_HEADER_REPEAT_THRESHOLD,
) -> ParsedCsvResult:
    """Read and parse a CSV file from disk off the event loop."""
    raw = await asyncio.to_thread(csv_path.read_bytes)
    return await parse_csv_bytes(raw, header_repeat_threshold=header_repeat_threshold)


def _parse_text_sync(raw: bytes) -> ParsedTextResult:
    decoded, encoding, has_bom = _decode_bytes_with_bom(raw)
    normalized = to_nfc(decoded).replace("\r\n", "\n").replace("\r", "\n").strip()
    line_count = len(normalized.splitlines()) if normalized else 0
    return ParsedTextResult(
        markdown_content=normalized,
        encoding=encoding,
        has_bom=has_bom,
        line_count=line_count,
    )


async def parse_text_bytes(raw: bytes) -> ParsedTextResult:
    """Decode Markdown or plain-text bytes with UTF-8/BOM safety off the event loop."""
    return await asyncio.to_thread(_parse_text_sync, raw)


async def parse_text_file(text_path: Path) -> ParsedTextResult:
    """Read and decode a Markdown or plain-text file from disk off the event loop."""
    raw = await asyncio.to_thread(text_path.read_bytes)
    return await parse_text_bytes(raw)


def _to_rgb_white_bg(img: Image.Image) -> Image.Image:
    if img.mode == "RGB":
        return img
    if img.mode in {"RGBA", "LA", "PA"} or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        background = Image.new("RGB", rgba.size, (255, 255, 255))
        background.paste(rgba, mask=rgba.getchannel("A"))
        rgba.close()
        return background
    return img.convert("RGB")


def _compute_blur_metrics(rgb_img: Image.Image) -> tuple[float, float, float]:
    """Compute pure-Pillow Laplacian variance (offset=128) and edge mean energy."""
    analysis = rgb_img.copy()
    try:
        if max(analysis.size) > _BLUR_ANALYSIS_MAX_DIM_PX:
            analysis.thumbnail(
                (_BLUR_ANALYSIS_MAX_DIM_PX, _BLUR_ANALYSIS_MAX_DIM_PX),
                Image.Resampling.LANCZOS,
            )
        gray = analysis.convert("L")
        try:
            lap_kernel = ImageFilter.Kernel(
                size=(3, 3),
                kernel=[0, 1, 0, 1, -4, 1, 0, 1, 0],
                scale=1,
                offset=128,
            )
            lap = gray.filter(lap_kernel)
            try:
                # Pillow leaves the 1px outer border unfiltered, skewing variance on white margins.
                if lap.width > 4 and lap.height > 4:  # noqa: PLR2004
                    interior = lap.crop((1, 1, lap.width - 1, lap.height - 1))
                    try:
                        lap_var = float(ImageStat.Stat(interior).var[0])
                    finally:
                        interior.close()
                else:
                    lap_var = float(ImageStat.Stat(lap).var[0])
            finally:
                lap.close()
            edges = gray.filter(ImageFilter.FIND_EDGES)
            try:
                edge_mean = float(ImageStat.Stat(edges).mean[0])
            finally:
                edges.close()
        finally:
            gray.close()
    finally:
        analysis.close()

    # Smooth monotonic mapping [0.0, 1.0] where 1.0 = sharp and 0.0 = blurry.
    blur_score = lap_var / (lap_var + _LAPLACIAN_SIGMOID_MIDPOINT)
    return round(lap_var, 4), round(edge_mean, 4), round(blur_score, 4)


def _preprocess_image_sync(
    raw: bytes,
    *,
    max_dim_px: int = DEFAULT_VISION_MAX_IMAGE_DIM_PX,
    blur_threshold: float = DEFAULT_BLUR_LAPLACIAN_THRESHOLD,
) -> PreprocessedImageResult:
    with Image.open(io.BytesIO(raw)) as src:
        orig_w, orig_h = src.size
        src_format = (src.format or "PNG").upper()
        exif = src.getexif()
        orientation = exif.get(_EXIF_ORIENTATION_TAG, 1) if exif else 1
        transposed = ImageOps.exif_transpose(src)
        exif_transposed = orientation not in {1, None}

    rgb = _to_rgb_white_bg(transposed)
    if rgb is not transposed:
        transposed.close()
    try:
        if max(rgb.size) > max_dim_px:
            rgb.thumbnail((max_dim_px, max_dim_px), Image.Resampling.LANCZOS)
        out_w, out_h = rgb.size
        lap_var, edge_mean, blur_score = _compute_blur_metrics(rgb)

        out_format = src_format if src_format in {"PNG", "JPEG", "WEBP"} else "PNG"
        mime_type = {
            "PNG": "image/png",
            "JPEG": "image/jpeg",
            "WEBP": "image/webp",
        }[out_format]
        buf = io.BytesIO()
        save_kwargs = {"quality": 90} if out_format in {"JPEG", "WEBP"} else {}
        rgb.save(buf, format=out_format, **save_kwargs)
        return PreprocessedImageResult(
            image_bytes=buf.getvalue(),
            mime_type=mime_type,
            width=out_w,
            height=out_h,
            original_width=orig_w,
            original_height=orig_h,
            exif_transposed=exif_transposed,
            laplacian_variance=lap_var,
            edge_mean=edge_mean,
            blur_score=blur_score,
            is_blurry=lap_var < blur_threshold,
        )
    finally:
        rgb.close()


async def preprocess_image_bytes(
    raw: bytes,
    *,
    max_dim_px: int = DEFAULT_VISION_MAX_IMAGE_DIM_PX,
    blur_threshold: float = DEFAULT_BLUR_LAPLACIAN_THRESHOLD,
) -> PreprocessedImageResult:
    """EXIF-transpose, RGB-normalize, downscale, and score blur off the event loop."""
    return await asyncio.to_thread(
        _preprocess_image_sync,
        raw,
        max_dim_px=max_dim_px,
        blur_threshold=blur_threshold,
    )


async def preprocess_image_file(
    image_path: Path,
    *,
    max_dim_px: int = DEFAULT_VISION_MAX_IMAGE_DIM_PX,
    blur_threshold: float = DEFAULT_BLUR_LAPLACIAN_THRESHOLD,
) -> PreprocessedImageResult:
    """Read and preprocess a standalone image file off the event loop."""
    raw = await asyncio.to_thread(image_path.read_bytes)
    return await preprocess_image_bytes(
        raw,
        max_dim_px=max_dim_px,
        blur_threshold=blur_threshold,
    )
