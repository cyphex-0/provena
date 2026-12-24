from __future__ import annotations

import argparse
import asyncio
import contextlib
import ctypes
import gc
import json
import os
import sys
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import pdfplumber
import pypdfium2  # type: ignore[import-untyped]
import pypdfium2.raw as pdfium_c  # type: ignore[import-untyped]
from PIL import ImageStat

from provena.core.errors import EncryptedOrCorruptedFileError, ProvenaValidationError

PROTOCOL_VERSION = 1
MAX_STDERR_BYTES = 8192
_STDERR_READ_CHUNK = 4096
_DEFAULT_INK_SAMPLE_DIM_PX = 256
_DEFAULT_RENDER_MAX_DIM_PX = 1600
_MAX_RENDER_SCALE = 2.5
_MAX_INK_SCALE = 2.0
_MAX_OBJECT_DEPTH = 5
_GC_PAGE_INTERVAL = 10
_LINE_GROUP_Y_TOLERANCE_PT = 4.0
_NON_WHITE_LUMA_CUTOFF = 245

PdfIsolationMode = Literal["subprocess", "locked"]
RenderImageFormat = Literal["png", "webp"]

# pypdfium2 is strictly NOT thread-safe even across distinct documents.
# Single global lock shared across the entire backend (re-exported by validation.py).
_PDFIUM_LOCK = threading.Lock()

_ALLOWED_ENV_KEYS: tuple[str, ...] = (
    "PATH",
    "SYSTEMROOT",
    "WINDIR",
    "COMSPEC",
    "PATHEXT",
    "TEMP",
    "TMP",
    "TMPDIR",
    "HOME",
    "USERPROFILE",
    "LOCALAPPDATA",
    "APPDATA",
    "LD_LIBRARY_PATH",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "NUMBER_OF_PROCESSORS",
    "PROCESSOR_ARCHITECTURE",
)


class PdfWorkerError(RuntimeError):
    """Raised when the isolated PDF worker returns an unexpected failure."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class PdfProbeResult:
    """Lightweight PDF integrity + metadata probe result."""

    page_count: int
    metadata: dict[str, str | None]


@dataclass(frozen=True)
class PdfPageInspection:
    """Per-page raw text, font, geometry, and ink metrics extracted by pypdfium2."""

    page_number: int
    width_pt: float
    height_pt: float
    rotation: int
    text: str
    char_count: int
    non_ws_char_count: int
    font_names: tuple[str, ...]
    image_count: int
    image_coverage_ratio: float
    path_count: int
    ink_variance: float
    ink_non_white_ratio: float
    column_layout_score: float


@dataclass(frozen=True)
class PdfRawTable:
    """Raw table extracted from a digital PDF page via pdfplumber."""

    table_index: int
    bbox: tuple[float, float, float, float]
    rows: tuple[tuple[str, ...], ...]
    column_count: int
    header_row: tuple[str, ...]
    has_explicit_borders: bool
    empty_cell_ratio: float


@dataclass(frozen=True)
class PdfTextBlock:
    """Non-table prose line with page coordinates for reading-order interleaving."""

    text: str
    x0: float
    top: float
    x1: float
    bottom: float


@dataclass(frozen=True)
class PdfPageTables:
    """pdfplumber extraction payload for one digital PDF page."""

    page_number: int
    page_width: float
    page_height: float
    tables: tuple[PdfRawTable, ...]
    text_blocks: tuple[PdfTextBlock, ...]
    plumber_font_names: tuple[str, ...]


@dataclass(frozen=True)
class PdfRenderedPage:
    """On-disk rendered page image produced by pdf_worker."""

    page_number: int
    path: Path
    width: int
    height: int
    byte_size: int
    mime_type: str


def _src_root_dir() -> str:
    # .../backend/src/provena/ingestion/pdf_worker.py -> .../backend/src
    return str(Path(__file__).resolve().parents[2])


def _subprocess_module_args() -> tuple[str, ...]:
    return ("-m", "provena.ingestion.pdf_worker")


def build_worker_env() -> dict[str, str]:
    """Construct a minimal, secret-free environment for the isolated PDF subprocess."""
    env: dict[str, str] = {}
    for key in _ALLOWED_ENV_KEYS:
        val = os.environ.get(key)
        if val is not None:
            env[key] = val
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"

    src_dir = _src_root_dir()
    existing_pp = os.environ.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{src_dir}{os.pathsep}{existing_pp}" if existing_pp else src_dir
    return env


def _flush_pdfplumber_page(page: Any) -> None:
    """Release pdfplumber cached objects/layout to keep in-process memory bounded."""
    flush = getattr(page, "flush_cache", None)
    if callable(flush):
        flush()
    page_dict: dict[str, Any] | None = getattr(page, "__dict__", None)
    if page_dict is not None:
        for attr in ("_objects", "_layout"):
            if attr in page_dict:
                page_dict[attr] = None


def _validate_page_numbers(raw_pages: list[int] | None, page_count: int) -> list[int]:
    if raw_pages is None:
        return list(range(1, page_count + 1))
    if not raw_pages:
        return []
    validated: list[int] = []
    seen: set[int] = set()
    for p in raw_pages:
        if isinstance(p, bool) or not isinstance(p, int):
            msg = f"Page number must be an integer, got {p!r}."
            raise ValueError(msg)  # noqa: TRY004
        if p < 1 or p > page_count:
            msg = f"Requested page {p} is out of range (1..{page_count})."
            raise ValueError(msg)
        if p not in seen:
            seen.add(p)
            validated.append(p)
    return validated


def _read_font_string(getter: Any, font_handle: Any) -> str:
    size = int(getter(font_handle, None, 0))
    if size <= 1:
        return ""
    buf = ctypes.create_string_buffer(size)
    written = int(getter(font_handle, buf, size))
    if written <= 1:
        return ""
    return buf.value.decode("utf-8", errors="replace").strip()


def _extract_page_fonts(page: Any) -> list[str]:
    """Collect unique embedded base/family font names without closing borrowed handles."""
    fonts: set[str] = set()
    for obj in page.get_objects(filter=[pdfium_c.FPDF_PAGEOBJ_TEXT], max_depth=_MAX_OBJECT_DEPTH):
        font_handle = pdfium_c.FPDFTextObj_GetFont(obj.raw)
        if not font_handle:
            continue
        base_name = _read_font_string(pdfium_c.FPDFFont_GetBaseFontName, font_handle)
        if base_name:
            fonts.add(base_name)
        family_name = _read_font_string(pdfium_c.FPDFFont_GetFamilyName, font_handle)
        if family_name:
            fonts.add(family_name)
    return sorted(fonts)


def _compute_image_metrics(page: Any, width_pt: float, height_pt: float) -> tuple[int, float]:
    page_area = width_pt * height_pt
    if page_area <= 0:
        return 0, 0.0
    count = 0
    covered = 0.0
    for obj in page.get_objects(filter=[pdfium_c.FPDF_PAGEOBJ_IMAGE], max_depth=_MAX_OBJECT_DEPTH):
        count += 1
        try:
            left, bottom, right, top = obj.get_bounds()
        except Exception:  # noqa: BLE001, S112
            continue
        ix0 = max(0.0, min(width_pt, float(left)))
        iy0 = max(0.0, min(height_pt, float(bottom)))
        ix1 = max(0.0, min(width_pt, float(right)))
        iy1 = max(0.0, min(height_pt, float(top)))
        if ix1 > ix0 and iy1 > iy0:
            covered += (ix1 - ix0) * (iy1 - iy0)
    return count, min(1.0, max(0.0, covered / page_area))


def _compute_ink_stats(
    page: Any,
    width_pt: float,
    height_pt: float,
    ink_sample_dim_px: int,
) -> tuple[float, float]:
    max_dim = max(width_pt, height_pt)
    if max_dim <= 0:
        return 0.0, 0.0
    scale = min(ink_sample_dim_px / max_dim, _MAX_INK_SCALE)
    bitmap = None
    pil_img = None
    gray = None
    try:
        bitmap = page.render(scale=max(0.05, scale))
        pil_img = bitmap.to_pil()
        gray = pil_img.convert("L")
        variance = float(ImageStat.Stat(gray).var[0])
        hist = gray.histogram()
        total_px = sum(hist)
        non_white = sum(hist[:_NON_WHITE_LUMA_CUTOFF])
        non_white_ratio = (non_white / total_px) if total_px > 0 else 0.0
        return round(variance, 4), round(non_white_ratio, 6)
    finally:
        if gray is not None:
            gray.close()
        if pil_img is not None:
            pil_img.close()
        if bitmap is not None:
            bitmap.close()


def _compute_column_layout_score(page: Any, width_pt: float) -> float:  # noqa: C901
    """Heuristic detecting dense 3+ column visual layouts separated by whitespace gutters."""
    if width_pt <= 0:
        return 0.0
    num_bins = 20
    bin_counts = [0] * num_bins
    narrow_objs = 0
    for obj in page.get_objects(filter=[pdfium_c.FPDF_PAGEOBJ_TEXT], max_depth=_MAX_OBJECT_DEPTH):
        try:
            left, _bottom, right, _top = obj.get_bounds()
        except Exception:  # noqa: BLE001, S112
            continue
        obj_w = max(0.0, float(right) - float(left))
        if obj_w <= 0 or obj_w >= width_pt * 0.42:
            continue
        narrow_objs += 1
        center = (float(left) + float(right)) / 2.0
        bin_idx = min(num_bins - 1, max(0, int((center / width_pt) * num_bins)))
        bin_counts[bin_idx] += 1

    if narrow_objs < 30:  # noqa: PLR2004
        return 0.0

    # Group contiguous populated bins into vertical column bands.
    bands: list[int] = []
    cur_count = 0
    min_bin_density = max(4, narrow_objs // 12)
    for count in bin_counts:
        if count >= min_bin_density:
            cur_count += count
        elif cur_count > 0:
            bands.append(cur_count)
            cur_count = 0
    if cur_count > 0:
        bands.append(cur_count)

    significant_bands = [b for b in bands if b >= 8]  # noqa: PLR2004
    if len(significant_bands) >= 3:  # noqa: PLR2004
        return 0.85
    if len(significant_bands) == 2:  # noqa: PLR2004
        return 0.35
    return 0.1


def _handle_probe_sync(payload: dict[str, Any]) -> dict[str, Any]:
    pdf_path = str(payload["pdf_path"])
    doc: pypdfium2.PdfDocument | None = None
    try:
        doc = pypdfium2.PdfDocument(pdf_path)
        page_count = len(doc)
        if page_count <= 0:
            return {
                "protocol_version": PROTOCOL_VERSION,
                "ok": False,
                "error_code": "ENCRYPTED_OR_CORRUPTED_FILE",
                "error_message": "PDF contains no readable pages.",
            }
        raw_meta = doc.get_metadata_dict()
        metadata: dict[str, str | None] = {
            "title": raw_meta.get("Title") or None,
            "author": raw_meta.get("Author") or None,
            "subject": raw_meta.get("Subject") or None,
            "keywords": raw_meta.get("Keywords") or None,
            "creator": raw_meta.get("Creator") or None,
            "producer": raw_meta.get("Producer") or None,
            "creation_date": raw_meta.get("CreationDate") or None,
            "mod_date": raw_meta.get("ModDate") or None,
        }
    except Exception:  # noqa: BLE001
        return {
            "protocol_version": PROTOCOL_VERSION,
            "ok": False,
            "error_code": "ENCRYPTED_OR_CORRUPTED_FILE",
            "error_message": "Cannot read encrypted/corrupted PDF file.",
        }
    else:
        return {
            "protocol_version": PROTOCOL_VERSION,
            "ok": True,
            "page_count": page_count,
            "metadata": metadata,
        }
    finally:
        if doc is not None:
            doc.close()


def _handle_inspect_sync(payload: dict[str, Any]) -> dict[str, Any]:
    pdf_path = str(payload["pdf_path"])
    requested_pages: list[int] | None = payload.get("pages")
    ink_sample_dim_px = int(payload.get("ink_sample_dim_px", _DEFAULT_INK_SAMPLE_DIM_PX))
    doc: pypdfium2.PdfDocument | None = None
    try:
        doc = pypdfium2.PdfDocument(pdf_path)
        page_count = len(doc)
        if page_count <= 0:
            return {
                "protocol_version": PROTOCOL_VERSION,
                "ok": False,
                "error_code": "ENCRYPTED_OR_CORRUPTED_FILE",
                "error_message": "PDF contains no readable pages.",
            }
        try:
            pages_to_read = _validate_page_numbers(requested_pages, page_count)
        except ValueError as exc:
            return {
                "protocol_version": PROTOCOL_VERSION,
                "ok": False,
                "error_code": "VALIDATION_ERROR",
                "error_message": str(exc),
            }

        results: list[dict[str, Any]] = []
        for idx, page_num in enumerate(pages_to_read, start=1):
            page = None
            textpage = None
            try:
                page = doc[page_num - 1]
                width_pt, height_pt = page.get_size()
                rotation = int(page.get_rotation())
                textpage = page.get_textpage()
                char_count = int(textpage.count_chars())
                text = textpage.get_text_range() if char_count > 0 else ""
                non_ws_chars = sum(1 for ch in text if not ch.isspace())
                font_names = _extract_page_fonts(page)
                image_count, image_coverage = _compute_image_metrics(
                    page, float(width_pt), float(height_pt)
                )
                path_count = sum(
                    1
                    for _ in page.get_objects(
                        filter=[pdfium_c.FPDF_PAGEOBJ_PATH], max_depth=_MAX_OBJECT_DEPTH
                    )
                )
                ink_var, ink_non_white = _compute_ink_stats(
                    page, float(width_pt), float(height_pt), ink_sample_dim_px
                )
                col_score = _compute_column_layout_score(page, float(width_pt))
                results.append(
                    {
                        "page_number": page_num,
                        "width_pt": round(float(width_pt), 2),
                        "height_pt": round(float(height_pt), 2),
                        "rotation": rotation,
                        "text": text,
                        "char_count": char_count,
                        "non_ws_char_count": non_ws_chars,
                        "font_names": font_names,
                        "image_count": image_count,
                        "image_coverage_ratio": round(image_coverage, 6),
                        "path_count": path_count,
                        "ink_variance": ink_var,
                        "ink_non_white_ratio": ink_non_white,
                        "column_layout_score": col_score,
                    }
                )
            finally:
                if textpage is not None:
                    textpage.close()
                if page is not None:
                    page.close()
            if idx % _GC_PAGE_INTERVAL == 0:
                gc.collect()
    except Exception:  # noqa: BLE001
        return {
            "protocol_version": PROTOCOL_VERSION,
            "ok": False,
            "error_code": "ENCRYPTED_OR_CORRUPTED_FILE",
            "error_message": "Cannot read encrypted/corrupted PDF file.",
        }
    else:
        return {
            "protocol_version": PROTOCOL_VERSION,
            "ok": True,
            "page_count": page_count,
            "pages": results,
        }
    finally:
        if doc is not None:
            doc.close()


def _clean_cell_text(raw: Any) -> str:
    if raw is None:
        return ""
    return str(raw).replace("\r\n", "\n").replace("\r", "\n").strip()


def _bbox_contains_point(
    bbox: tuple[float, float, float, float],
    x: float,
    y: float,
    *,
    pad: float = 1.5,
) -> bool:
    x0, top, x1, bottom = bbox
    return (x0 - pad) <= x <= (x1 + pad) and (top - pad) <= y <= (bottom + pad)


def _group_words_into_blocks(
    words: list[dict[str, Any]],
    table_bboxes: list[tuple[float, float, float, float]],
) -> list[dict[str, Any]]:
    filtered: list[dict[str, Any]] = []
    for word in words:
        cx = (float(word["x0"]) + float(word["x1"])) / 2.0
        cy = (float(word["top"]) + float(word["bottom"])) / 2.0
        if any(_bbox_contains_point(bb, cx, cy) for bb in table_bboxes):
            continue
        filtered.append(word)

    filtered.sort(key=lambda w: (float(w["top"]), float(w["x0"])))
    blocks: list[dict[str, Any]] = []
    current: list[dict[str, Any]] = []
    cur_top = 0.0

    def _emit_line(items: list[dict[str, Any]]) -> None:
        if not items:
            return
        items.sort(key=lambda w: float(w["x0"]))
        text = " ".join(str(w["text"]).strip() for w in items if str(w["text"]).strip())
        if not text:
            return
        blocks.append(
            {
                "text": text,
                "x0": round(min(float(w["x0"]) for w in items), 2),
                "top": round(min(float(w["top"]) for w in items), 2),
                "x1": round(max(float(w["x1"]) for w in items), 2),
                "bottom": round(max(float(w["bottom"]) for w in items), 2),
            }
        )

    for word in filtered:
        w_top = float(word["top"])
        if not current or abs(w_top - cur_top) <= _LINE_GROUP_Y_TOLERANCE_PT:
            if not current:
                cur_top = w_top
            current.append(word)
        else:
            _emit_line(current)
            current = [word]
            cur_top = w_top
    _emit_line(current)
    return blocks


def _handle_extract_tables_sync(payload: dict[str, Any]) -> dict[str, Any]:
    pdf_path = str(payload["pdf_path"])
    requested_pages: list[int] | None = payload.get("pages")
    try:
        with pdfplumber.open(pdf_path) as pdf:
            page_count = len(pdf.pages)
            if page_count <= 0:
                return {
                    "protocol_version": PROTOCOL_VERSION,
                    "ok": False,
                    "error_code": "ENCRYPTED_OR_CORRUPTED_FILE",
                    "error_message": "PDF contains no readable pages.",
                }
            try:
                pages_to_read = _validate_page_numbers(requested_pages, page_count)
            except ValueError as exc:
                return {
                    "protocol_version": PROTOCOL_VERSION,
                    "ok": False,
                    "error_code": "VALIDATION_ERROR",
                    "error_message": str(exc),
                }

            output_pages: list[dict[str, Any]] = []
            for idx, page_num in enumerate(pages_to_read, start=1):
                page = pdf.pages[page_num - 1]
                try:
                    found_tables = page.find_tables()
                    raw_tables: list[dict[str, Any]] = []
                    table_bboxes: list[tuple[float, float, float, float]] = []
                    for tbl_idx, tbl in enumerate(found_tables):
                        extracted = tbl.extract() or []
                        cleaned_rows = [
                            [_clean_cell_text(cell) for cell in row]
                            for row in extracted
                            if row and any(_clean_cell_text(c) for c in row)
                        ]
                        if not cleaned_rows:
                            continue
                        col_count = max(len(r) for r in cleaned_rows)
                        normalized_rows = [r + [""] * (col_count - len(r)) for r in cleaned_rows]
                        total_cells = col_count * len(normalized_rows)
                        empty_cells = sum(1 for r in normalized_rows for c in r if not c)
                        bbox = tuple(round(float(v), 2) for v in tbl.bbox)
                        table_bboxes.append((bbox[0], bbox[1], bbox[2], bbox[3]))
                        raw_tables.append(
                            {
                                "table_index": tbl_idx,
                                "bbox": list(bbox),
                                "rows": normalized_rows,
                                "column_count": col_count,
                                "header_row": normalized_rows[0],
                                "has_explicit_borders": True,
                                "empty_cell_ratio": round(
                                    (empty_cells / total_cells) if total_cells else 0.0, 4
                                ),
                            }
                        )

                    words = page.extract_words(keep_blank_chars=False, use_text_flow=False) or []
                    text_blocks = _group_words_into_blocks(words, table_bboxes)
                    plumber_fonts = sorted(
                        {
                            str(ch.get("fontname", "")).strip()
                            for ch in (page.chars or [])
                            if str(ch.get("fontname", "")).strip()
                        }
                    )
                    output_pages.append(
                        {
                            "page_number": page_num,
                            "page_width": round(float(page.width), 2),
                            "page_height": round(float(page.height), 2),
                            "tables": raw_tables,
                            "text_blocks": text_blocks,
                            "plumber_font_names": plumber_fonts,
                        }
                    )
                finally:
                    _flush_pdfplumber_page(page)
                if idx % _GC_PAGE_INTERVAL == 0:
                    gc.collect()
    except Exception:  # noqa: BLE001
        return {
            "protocol_version": PROTOCOL_VERSION,
            "ok": False,
            "error_code": "ENCRYPTED_OR_CORRUPTED_FILE",
            "error_message": "Cannot read encrypted/corrupted PDF file.",
        }
    else:
        return {
            "protocol_version": PROTOCOL_VERSION,
            "ok": True,
            "pages": output_pages,
        }


def _render_single_page(  # noqa: PLR0913
    doc: Any,
    page_num: int,
    *,
    resolved_out: Path,
    max_dim_px: int,
    image_format: str,
    mime_type: str,
) -> dict[str, Any]:
    page = None
    bitmap = None
    pil_img = None
    try:
        page = doc[page_num - 1]
        width_pt, height_pt = page.get_size()
        max_pt = max(float(width_pt), float(height_pt), 1.0)
        scale = min(max_dim_px / max_pt, _MAX_RENDER_SCALE)
        bitmap = page.render(scale=max(0.1, scale))
        pil_img = bitmap.to_pil().convert("RGB")
        if max(pil_img.size) > max_dim_px:
            pil_img.thumbnail((max_dim_px, max_dim_px))

        out_path = (resolved_out / f"page_{page_num}.{image_format}").resolve()
        if not out_path.is_relative_to(resolved_out):
            err_code = "VALIDATION_ERROR"
            msg = "Render output path escapes output_dir."
            raise PdfWorkerError(err_code, msg)
        save_kwargs: dict[str, Any] = {"quality": 85} if image_format == "webp" else {}
        pil_img.save(out_path, format=image_format.upper(), **save_kwargs)
        return {
            "page_number": page_num,
            "path": str(out_path),
            "width": pil_img.size[0],
            "height": pil_img.size[1],
            "byte_size": out_path.stat().st_size,
            "mime_type": mime_type,
        }
    finally:
        if pil_img is not None:
            pil_img.close()
        if bitmap is not None:
            bitmap.close()
        if page is not None:
            page.close()


def _error_response(code: str, message: str) -> dict[str, Any]:
    return {
        "protocol_version": PROTOCOL_VERSION,
        "ok": False,
        "error_code": code,
        "error_message": message,
    }


def _handle_render_sync(payload: dict[str, Any]) -> dict[str, Any]:
    pdf_path = str(payload["pdf_path"])
    requested_pages: list[int] | None = payload.get("pages")
    output_dir = Path(str(payload["output_dir"]))
    max_dim_px = int(payload.get("max_dim_px", _DEFAULT_RENDER_MAX_DIM_PX))
    image_format = str(payload.get("image_format", "png")).lower()
    if image_format not in {"png", "webp"} or not output_dir.is_dir():
        msg = (
            f"Unsupported render image format: {image_format!r}."
            if image_format not in {"png", "webp"}
            else "Render output directory does not exist."
        )
        return _error_response("VALIDATION_ERROR", msg)

    mime_type = "image/png" if image_format == "png" else "image/webp"
    doc: pypdfium2.PdfDocument | None = None
    try:
        doc = pypdfium2.PdfDocument(pdf_path)
        page_count = len(doc)
        if page_count <= 0:
            return _error_response("ENCRYPTED_OR_CORRUPTED_FILE", "PDF contains no readable pages.")
        try:
            pages_to_render = _validate_page_numbers(requested_pages, page_count)
        except ValueError as exc:
            return _error_response("VALIDATION_ERROR", str(exc))

        resolved_out = output_dir.resolve()
        rendered = [
            _render_single_page(
                doc,
                page_num,
                resolved_out=resolved_out,
                max_dim_px=max_dim_px,
                image_format=image_format,
                mime_type=mime_type,
            )
            for page_num in pages_to_render
        ]
    except PdfWorkerError as exc:
        return _error_response(exc.code, exc.message)
    except Exception:  # noqa: BLE001
        return _error_response(
            "ENCRYPTED_OR_CORRUPTED_FILE", "Cannot read encrypted/corrupted PDF file."
        )
    else:
        return {"protocol_version": PROTOCOL_VERSION, "ok": True, "pages": rendered}
    finally:
        if doc is not None:
            doc.close()


def _execute_command_sync(payload: dict[str, Any]) -> dict[str, Any]:
    cmd = payload.get("command")
    if cmd == "probe":
        return _handle_probe_sync(payload)
    if cmd == "inspect":
        return _handle_inspect_sync(payload)
    if cmd == "extract_tables":
        return _handle_extract_tables_sync(payload)
    if cmd == "render":
        return _handle_render_sync(payload)
    return {
        "protocol_version": PROTOCOL_VERSION,
        "ok": False,
        "error_code": "VALIDATION_ERROR",
        "error_message": f"Unknown pdf_worker command: {cmd!r}.",
    }


def _execute_locked_sync(payload: dict[str, Any]) -> dict[str, Any]:
    with _PDFIUM_LOCK:
        return _execute_command_sync(payload)


async def _drain_stderr_tail(
    stream: asyncio.StreamReader | None,
    max_bytes: int = MAX_STDERR_BYTES,
) -> bytes:
    """Read subprocess stderr continuously while keeping only the last ``max_bytes``."""
    if stream is None:
        return b""
    tail = bytearray()
    while True:
        chunk = await stream.read(_STDERR_READ_CHUNK)
        if not chunk:
            break
        tail.extend(chunk)
        if len(tail) > max_bytes:
            del tail[: len(tail) - max_bytes]
    return bytes(tail)


async def _run_in_subprocess(
    payload: dict[str, Any],
    *,
    timeout_seconds: float,
) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="provena-pdfw-") as tmp_dir:
        req_path = Path(tmp_dir) / "request.json"
        resp_path = Path(tmp_dir) / "response.json"
        await asyncio.to_thread(req_path.write_text, json.dumps(payload), encoding="utf-8")

        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            *_subprocess_module_args(),
            "--request-file",
            str(req_path),
            "--response-file",
            str(resp_path),
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
            env=build_worker_env(),
        )
        stderr_task = asyncio.create_task(_drain_stderr_tail(proc.stderr))
        try:
            await asyncio.wait_for(proc.wait(), timeout=timeout_seconds)
            stderr_tail = await stderr_task
        except BaseException:
            if proc.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    proc.kill()
            await proc.wait()
            stderr_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await stderr_task
            raise

        if proc.returncode != 0:
            err_text = stderr_tail.decode("utf-8", errors="replace").strip()
            err_code = "WORKER_CRASHED"
            msg = f"pdf_worker exited with status {proc.returncode}: {err_text[:400]}"
            raise PdfWorkerError(err_code, msg)

        if not await asyncio.to_thread(resp_path.exists):
            err_code = "WORKER_EMPTY_RESPONSE"
            msg = "pdf_worker exited cleanly without writing a response file."
            raise PdfWorkerError(err_code, msg)

        raw_resp = await asyncio.to_thread(resp_path.read_text, encoding="utf-8")
        decoded = json.loads(raw_resp)
        if not isinstance(decoded, dict):
            err_code = "WORKER_INVALID_JSON"
            msg = "pdf_worker returned malformed non-object JSON payload."
            raise PdfWorkerError(err_code, msg)
        return decoded


def _raise_for_worker_error(response: dict[str, Any]) -> None:
    if response.get("ok") is True:
        return
    code = str(response.get("error_code") or "WORKER_ERROR")
    message = str(response.get("error_message") or "PDF worker error.")
    if code == "ENCRYPTED_OR_CORRUPTED_FILE":
        raise EncryptedOrCorruptedFileError(message)
    if code == "VALIDATION_ERROR":
        raise ProvenaValidationError(message)
    raise PdfWorkerError(code, message)


async def run_pdf_command(
    payload: dict[str, Any],
    *,
    semaphore: asyncio.Semaphore,
    isolation_mode: PdfIsolationMode = "subprocess",
    timeout_seconds: float = 60.0,
) -> dict[str, Any]:
    """Execute one pdf_worker IPC command under the shared heavy-task semaphore."""
    async with semaphore:
        if isolation_mode == "subprocess":
            response = await _run_in_subprocess(payload, timeout_seconds=timeout_seconds)
        else:
            response = await asyncio.to_thread(_execute_locked_sync, payload)
    _raise_for_worker_error(response)
    return response


async def probe_pdf_async(
    pdf_path: Path,
    *,
    semaphore: asyncio.Semaphore,
    isolation_mode: PdfIsolationMode = "subprocess",
    timeout_seconds: float = 30.0,
    max_total_pages: int | None = None,
) -> PdfProbeResult:
    """Validate a PDF file, read its page count/metadata, and enforce optional page cap."""
    resp = await run_pdf_command(
        {
            "protocol_version": PROTOCOL_VERSION,
            "command": "probe",
            "pdf_path": str(pdf_path),
        },
        semaphore=semaphore,
        isolation_mode=isolation_mode,
        timeout_seconds=timeout_seconds,
    )
    page_count = int(resp["page_count"])
    if max_total_pages is not None and page_count > max_total_pages:
        msg = f"PDF has {page_count} pages, exceeding maximum allowed {max_total_pages} pages."
        raise ProvenaValidationError(
            msg,
            details={"page_count": page_count, "max_total_pages": max_total_pages},
        )
    raw_meta = resp.get("metadata") or {}
    metadata: dict[str, str | None] = {
        str(k): (str(v) if v is not None else None) for k, v in raw_meta.items()
    }
    return PdfProbeResult(page_count=page_count, metadata=metadata)


def _parse_page_inspections(raw_pages: list[dict[str, Any]]) -> list[PdfPageInspection]:
    return [
        PdfPageInspection(
            page_number=int(p["page_number"]),
            width_pt=float(p["width_pt"]),
            height_pt=float(p["height_pt"]),
            rotation=int(p["rotation"]),
            text=str(p["text"]),
            char_count=int(p["char_count"]),
            non_ws_char_count=int(p["non_ws_char_count"]),
            font_names=tuple(str(fn) for fn in p.get("font_names", ())),
            image_count=int(p["image_count"]),
            image_coverage_ratio=float(p["image_coverage_ratio"]),
            path_count=int(p["path_count"]),
            ink_variance=float(p["ink_variance"]),
            ink_non_white_ratio=float(p["ink_non_white_ratio"]),
            column_layout_score=float(p["column_layout_score"]),
        )
        for p in raw_pages
    ]


async def inspect_pdf_async(  # noqa: PLR0913
    pdf_path: Path,
    *,
    semaphore: asyncio.Semaphore,
    pages: list[int] | None = None,
    isolation_mode: PdfIsolationMode = "subprocess",
    timeout_seconds: float = 60.0,
    ink_sample_dim_px: int = _DEFAULT_INK_SAMPLE_DIM_PX,
) -> list[PdfPageInspection]:
    """Inspect requested PDF pages (or all pages) via pypdfium2."""
    resp = await run_pdf_command(
        {
            "protocol_version": PROTOCOL_VERSION,
            "command": "inspect",
            "pdf_path": str(pdf_path),
            "pages": pages,
            "ink_sample_dim_px": ink_sample_dim_px,
        },
        semaphore=semaphore,
        isolation_mode=isolation_mode,
        timeout_seconds=timeout_seconds,
    )
    return _parse_page_inspections(list(resp.get("pages", ())))


async def inspect_pdf_batched(  # noqa: PLR0913
    pdf_path: Path,
    *,
    semaphore: asyncio.Semaphore,
    batch_size: int = 10,
    isolation_mode: PdfIsolationMode = "subprocess",
    timeout_seconds: float = 60.0,
    max_total_pages: int | None = None,
    ink_sample_dim_px: int = _DEFAULT_INK_SAMPLE_DIM_PX,
) -> list[PdfPageInspection]:
    """Inspect an entire PDF in bounded batches so subprocess/OS memory stays flat."""
    if batch_size < 1:
        msg = "batch_size must be >= 1."
        raise ValueError(msg)
    probe = await probe_pdf_async(
        pdf_path,
        semaphore=semaphore,
        isolation_mode=isolation_mode,
        timeout_seconds=timeout_seconds,
        max_total_pages=max_total_pages,
    )
    all_pages: list[PdfPageInspection] = []
    for start in range(1, probe.page_count + 1, batch_size):
        end = min(probe.page_count, start + batch_size - 1)
        batch = await inspect_pdf_async(
            pdf_path,
            semaphore=semaphore,
            pages=list(range(start, end + 1)),
            isolation_mode=isolation_mode,
            timeout_seconds=timeout_seconds,
            ink_sample_dim_px=ink_sample_dim_px,
        )
        all_pages.extend(batch)
    return all_pages


async def extract_tables_async(
    pdf_path: Path,
    *,
    pages: list[int],
    semaphore: asyncio.Semaphore,
    isolation_mode: PdfIsolationMode = "subprocess",
    timeout_seconds: float = 60.0,
) -> list[PdfPageTables]:
    """Extract tables and non-table prose blocks via pdfplumber for requested pages."""
    resp = await run_pdf_command(
        {
            "protocol_version": PROTOCOL_VERSION,
            "command": "extract_tables",
            "pdf_path": str(pdf_path),
            "pages": pages,
        },
        semaphore=semaphore,
        isolation_mode=isolation_mode,
        timeout_seconds=timeout_seconds,
    )
    parsed: list[PdfPageTables] = []
    for raw_page in resp.get("pages", ()):
        raw_tables = tuple(
            PdfRawTable(
                table_index=int(t["table_index"]),
                bbox=(
                    float(t["bbox"][0]),
                    float(t["bbox"][1]),
                    float(t["bbox"][2]),
                    float(t["bbox"][3]),
                ),
                rows=tuple(tuple(str(c) for c in row) for row in t["rows"]),
                column_count=int(t["column_count"]),
                header_row=tuple(str(c) for c in t["header_row"]),
                has_explicit_borders=bool(t["has_explicit_borders"]),
                empty_cell_ratio=float(t["empty_cell_ratio"]),
            )
            for t in raw_page.get("tables", ())
        )
        text_blocks = tuple(
            PdfTextBlock(
                text=str(b["text"]),
                x0=float(b["x0"]),
                top=float(b["top"]),
                x1=float(b["x1"]),
                bottom=float(b["bottom"]),
            )
            for b in raw_page.get("text_blocks", ())
        )
        parsed.append(
            PdfPageTables(
                page_number=int(raw_page["page_number"]),
                page_width=float(raw_page["page_width"]),
                page_height=float(raw_page["page_height"]),
                tables=raw_tables,
                text_blocks=text_blocks,
                plumber_font_names=tuple(str(fn) for fn in raw_page.get("plumber_font_names", ())),
            )
        )
    return parsed


async def render_pdf_pages_async(  # noqa: PLR0913
    pdf_path: Path,
    *,
    pages: list[int],
    output_dir: Path,
    semaphore: asyncio.Semaphore,
    max_dim_px: int = _DEFAULT_RENDER_MAX_DIM_PX,
    image_format: RenderImageFormat = "png",
    isolation_mode: PdfIsolationMode = "subprocess",
    timeout_seconds: float = 60.0,
) -> list[PdfRenderedPage]:
    """Render requested PDF pages to PNG/WebP files on disk scaled to ``max_dim_px``."""
    resp = await run_pdf_command(
        {
            "protocol_version": PROTOCOL_VERSION,
            "command": "render",
            "pdf_path": str(pdf_path),
            "pages": pages,
            "output_dir": str(output_dir),
            "max_dim_px": max_dim_px,
            "image_format": image_format,
        },
        semaphore=semaphore,
        isolation_mode=isolation_mode,
        timeout_seconds=timeout_seconds,
    )
    return [
        PdfRenderedPage(
            page_number=int(p["page_number"]),
            path=Path(str(p["path"])),
            width=int(p["width"]),
            height=int(p["height"]),
            byte_size=int(p["byte_size"]),
            mime_type=str(p["mime_type"]),
        )
        for p in resp.get("pages", ())
    ]


def _cli_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Isolated Provena PDF worker CLI.")
    parser.add_argument(
        "--request-file",
        default="-",
        help="Path to JSON request file, or '-' to read from stdin.",
    )
    parser.add_argument(
        "--response-file",
        default="-",
        help="Path to JSON response file, or '-' to write to stdout.",
    )
    args = parser.parse_args(argv)

    raw_req = (
        sys.stdin.read()
        if args.request_file == "-"
        else Path(args.request_file).read_text(encoding="utf-8")
    )
    try:
        payload = json.loads(raw_req)
        if not isinstance(payload, dict):
            msg = "Request payload must be a JSON object."
            raise ValueError(msg)  # noqa: TRY004, TRY301
        response = _execute_command_sync(payload)
    except Exception as exc:  # noqa: BLE001
        response = {
            "protocol_version": PROTOCOL_VERSION,
            "ok": False,
            "error_code": "VALIDATION_ERROR",
            "error_message": str(exc),
        }

    encoded = json.dumps(response, ensure_ascii=False)
    if args.response_file == "-":
        sys.stdout.write(encoded)
    else:
        Path(args.response_file).write_text(encoded, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli_main())
