from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class TableSpec:
    """Ruled table drawn with explicit PDF stroke lines for pdfplumber extraction."""

    x: float
    top_y: float
    col_widths: tuple[float, ...]
    row_height: float
    rows: tuple[tuple[str, ...], ...]
    font_size: float = 9.0


@dataclass(frozen=True)
class TextLineSpec:
    """Single positioned text line in PDF page coordinates (origin bottom-left)."""

    x: float
    y: float
    text: str
    font_key: str = "F1"
    font_size: float = 10.0


@dataclass(frozen=True)
class ImageSpec:
    """Inline RGB image XObject drawn on a page."""

    x: float
    y: float
    width: float
    height: float
    pixel_w: int = 32
    pixel_h: int = 32
    rgb_bytes: bytes | None = None


@dataclass(frozen=True)
class FormFontSpec:
    """Form XObject containing text using a specific font (tests recursive font extraction)."""

    x: float
    y: float
    text: str
    base_font: str
    font_size: float = 10.0


@dataclass(frozen=True)
class PageSpec:
    """Specification for one synthetic PDF 1.4 page."""

    width: float = 612.0
    height: float = 792.0
    lines: tuple[TextLineSpec, ...] = ()
    tables: tuple[TableSpec, ...] = ()
    images: tuple[ImageSpec, ...] = ()
    form_fonts: tuple[FormFontSpec, ...] = ()
    path_count: int = 0
    unicode_text: str | None = None
    unicode_y: float = 700.0
    custom_fonts: dict[str, str] = field(default_factory=dict)


def _escape_pdf_literal(raw: bytes) -> bytes:
    return (
        raw.replace(b"\\", b"\\\\")
        .replace(b"(", b"\\(")
        .replace(b")", b"\\)")
        .replace(b"\r", b"\\r")
        .replace(b"\n", b"\\n")
    )


def _build_tounicode_font_objects(
    next_id: int,
    text: str,
    base_font_name: str,
) -> tuple[int, int, list[tuple[int, bytes]], bytes]:
    """Build a minimal Type0/Identity-H font + ToUnicode CMap for exact Unicode extraction."""
    unique_chars = list(dict.fromkeys(ch for ch in text if ch != "\n"))
    if not unique_chars:
        unique_chars = [" "]
    char_to_gid = {ch: idx + 1 for idx, ch in enumerate(unique_chars)}

    bfchar_lines = [f"<{gid:04X}> <{ord(ch):04X}>" for ch, gid in char_to_gid.items()]
    cmap_body = (
        "/CIDInit /ProcSet findresource begin\n"
        "12 dict begin\n"
        "begincmap\n"
        "/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def\n"
        "/CMapName /Adobe-Identity-UCS def\n"
        "/CMapType 2 def\n"
        "1 begincodespacerange\n"
        "<0000> <FFFF>\n"
        "endcodespacerange\n"
        f"{len(bfchar_lines)} beginbfchar\n" + "\n".join(bfchar_lines) + "\nendbfchar\n"
        "endcmap\n"
        "CMapName currentdict /CMap defineresource pop\n"
        "end\n"
        "end\n"
    ).encode("ascii")

    cmap_id = next_id
    desc_id = next_id + 1
    cid_font_id = next_id + 2
    type0_id = next_id + 3

    objs = [
        (
            cmap_id,
            f"<< /Length {len(cmap_body)} >>\nstream\n".encode("ascii")
            + cmap_body
            + b"\nendstream",
        ),
        (
            desc_id,
            (
                f"<< /Type /FontDescriptor /FontName /{base_font_name} "
                "/Flags 4 /FontBBox [0 -200 1000 900] /ItalicAngle 0 "
                "/Ascent 800 /Descent -200 /CapHeight 700 /StemV 80 >>"
            ).encode("ascii"),
        ),
        (
            cid_font_id,
            (
                f"<< /Type /Font /Subtype /CIDFontType2 /BaseFont /{base_font_name} "
                "/CIDSystemInfo << /Registry (Adobe) /Ordering (Identity) /Supplement 0 >> "
                f"/FontDescriptor {desc_id} 0 R /DW 600 >>"
            ).encode("ascii"),
        ),
        (
            type0_id,
            (
                f"<< /Type /Font /Subtype /Type0 /BaseFont /{base_font_name} "
                f"/Encoding /Identity-H /DescendantFonts [{cid_font_id} 0 R] "
                f"/ToUnicode {cmap_id} 0 R >>"
            ).encode("ascii"),
        ),
    ]
    hex_encoded = "".join(f"{char_to_gid[ch]:04X}" for ch in text if ch != "\n").encode("ascii")
    return type0_id, next_id + 4, objs, hex_encoded


def _default_scan_rgb(width: int, height: int) -> bytes:
    """High-variance synthetic RGB pattern mimicking a scanned document page."""
    out = bytearray(width * height * 3)
    idx = 0
    for y in range(height):
        for x in range(width):
            val = 30 if ((y // 3) % 2 == 0 and (x // 4) % 3 != 0) else 240
            out[idx] = val
            out[idx + 1] = val
            out[idx + 2] = val
            idx += 3
    return bytes(out)


def _table_stream(spec: TableSpec) -> bytes:
    cmds: list[bytes] = [b"q 0.6 w 0 0 0 RG 0 0 0 rg"]
    total_w = sum(spec.col_widths)
    total_h = spec.row_height * len(spec.rows)
    bottom_y = spec.top_y - total_h

    # Horizontal rules.
    for r in range(len(spec.rows) + 1):
        y = spec.top_y - r * spec.row_height
        cmds.append(f"{spec.x:.1f} {y:.1f} m {spec.x + total_w:.1f} {y:.1f} l S".encode("ascii"))

    # Vertical rules.
    cx = spec.x
    for col_w in (*spec.col_widths, None):
        cmds.append(f"{cx:.1f} {bottom_y:.1f} m {cx:.1f} {spec.top_y:.1f} l S".encode("ascii"))
        if col_w is not None:
            cx += col_w

    # Cell text.
    for r_idx, row in enumerate(spec.rows):
        cx = spec.x
        baseline_y = spec.top_y - (r_idx + 0.68) * spec.row_height
        for c_idx, cell in enumerate(row):
            col_w = spec.col_widths[c_idx]
            encoded = _escape_pdf_literal(cell.encode("cp1252", errors="replace"))
            cmds.append(
                b"BT /F1 "
                + f"{spec.font_size:.1f}".encode("ascii")
                + b" Tf "
                + f"{cx + 4.0:.1f} {baseline_y:.1f}".encode("ascii")
                + b" Td ("
                + encoded
                + b") Tj ET"
            )
            cx += col_w

    cmds.append(b"Q")
    return b"\n".join(cmds)


def _serialize_pdf(
    objects: list[tuple[int, bytes]],
    root_id: int,
    info_id: int | None = None,
) -> bytes:
    ordered = sorted(objects, key=lambda pair: pair[0])
    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets: dict[int, int] = {}
    for obj_id, body in ordered:
        offsets[obj_id] = len(out)
        out.extend(f"{obj_id} 0 obj\n".encode("ascii"))
        out.extend(body)
        out.extend(b"\nendobj\n")

    xref_pos = len(out)
    max_id = ordered[-1][0]
    out.extend(f"xref\n0 {max_id + 1}\n".encode("ascii"))
    out.extend(b"0000000000 65535 f \n")
    for obj_id in range(1, max_id + 1):
        out.extend(f"{offsets.get(obj_id, 0):010d} 00000 n \n".encode("ascii"))

    info_entry = f" /Info {info_id} 0 R" if info_id is not None else ""
    out.extend(
        (
            f"trailer << /Size {max_id + 1} /Root {root_id} 0 R{info_entry} >>\n"
            f"startxref\n{xref_pos}\n%%EOF\n"
        ).encode("ascii")
    )
    return bytes(out)


def build_synthetic_pdf(  # noqa: C901, PLR0912, PLR0915
    pages: list[PageSpec],
    *,
    creation_date: str | None = None,
    title: str | None = None,
    unicode_base_font: str = "NotoSansBengali",
) -> bytes:
    """Build a valid PDF 1.4 byte buffer with accurate xref offsets."""
    if not pages:
        msg = "At least one PageSpec is required."
        raise ValueError(msg)

    objects: list[tuple[int, bytes]] = []
    catalog_id = 1
    pages_id = 2
    default_font_id = 3
    next_id = 4

    objects.append(
        (
            default_font_id,
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
        )
    )

    page_ids: list[int] = []
    for spec in pages:
        font_refs: dict[str, int] = {"F1": default_font_id}
        for fkey, base_font in spec.custom_fonts.items():
            fid = next_id
            next_id += 1
            objects.append(
                (
                    fid,
                    (
                        f"<< /Type /Font /Subtype /Type1 /BaseFont /{base_font} "
                        "/Encoding /WinAnsiEncoding >>"
                    ).encode("ascii"),
                )
            )
            font_refs[fkey] = fid

        stream_parts: list[bytes] = []
        for line in spec.lines:
            encoded = _escape_pdf_literal(line.text.encode("cp1252", errors="replace"))
            stream_parts.append(
                b"BT /"
                + line.font_key.encode("ascii")
                + b" "
                + f"{line.font_size:.1f}".encode("ascii")
                + b" Tf "
                + f"{line.x:.1f} {line.y:.1f}".encode("ascii")
                + b" Td ("
                + encoded
                + b") Tj ET"
            )

        if spec.unicode_text is not None:
            t0_id, next_id, u_objs, hex_text = _build_tounicode_font_objects(
                next_id,
                spec.unicode_text,
                unicode_base_font,
            )
            objects.extend(u_objs)
            font_refs["FU"] = t0_id
            stream_parts.append(
                b"BT /FU 12.0 Tf "
                + f"48.0 {spec.unicode_y:.1f}".encode("ascii")
                + b" Td <"
                + hex_text
                + b"> Tj ET"
            )

        stream_parts.extend(_table_stream(tbl) for tbl in spec.tables)

        if spec.path_count > 0:
            path_cmds = [b"q 0.5 w 0 0 0 RG"]
            for i in range(spec.path_count):
                y0 = 100.0 + (i % 40) * 10.0
                x0 = 60.0 + (i // 40) * 20.0
                path_cmds.append(f"{x0:.1f} {y0:.1f} m {x0 + 80.0:.1f} {y0 + 5.0:.1f} l S".encode())
            path_cmds.append(b"Q")
            stream_parts.append(b"\n".join(path_cmds))

        xobj_refs: dict[str, int] = {}
        for idx, img in enumerate(spec.images):
            img_id = next_id
            next_id += 1
            raw_rgb = (
                img.rgb_bytes
                if img.rgb_bytes is not None
                else _default_scan_rgb(img.pixel_w, img.pixel_h)
            )
            objects.append(
                (
                    img_id,
                    (
                        f"<< /Type /XObject /Subtype /Image /Width {img.pixel_w} "
                        f"/Height {img.pixel_h} /ColorSpace /DeviceRGB "
                        f"/BitsPerComponent 8 /Length {len(raw_rgb)} >>\nstream\n"
                    ).encode("ascii")
                    + raw_rgb
                    + b"\nendstream",
                )
            )
            name = f"Im{idx + 1}"
            xobj_refs[name] = img_id
            img_cmd = (
                f"q {img.width:.1f} 0 0 {img.height:.1f} {img.x:.1f} {img.y:.1f} cm /{name} Do Q"
            )
            stream_parts.append(img_cmd.encode("ascii"))

        for idx, form in enumerate(spec.form_fonts):
            ff_id = next_id
            fm_id = next_id + 1
            next_id += 2
            objects.append(
                (
                    ff_id,
                    (
                        f"<< /Type /Font /Subtype /Type1 /BaseFont /{form.base_font} "
                        "/Encoding /WinAnsiEncoding >>"
                    ).encode("ascii"),
                )
            )
            encoded = _escape_pdf_literal(form.text.encode("cp1252", errors="replace"))
            fm_stream = (
                b"BT /FF1 "
                + f"{form.font_size:.1f}".encode("ascii")
                + b" Tf "
                + f"{form.x:.1f} {form.y:.1f}".encode("ascii")
                + b" Td ("
                + encoded
                + b") Tj ET"
            )
            objects.append(
                (
                    fm_id,
                    (
                        "<< /Type /XObject /Subtype /Form /FormType 1 "
                        f"/BBox [0 0 {spec.width:.0f} {spec.height:.0f}] "
                        f"/Resources << /Font << /FF1 {ff_id} 0 R >> >> "
                        f"/Length {len(fm_stream)} >>\nstream\n"
                    ).encode("ascii")
                    + fm_stream
                    + b"\nendstream",
                )
            )
            name = f"Fm{idx + 1}"
            xobj_refs[name] = fm_id
            stream_parts.append(f"q /{name} Do Q".encode("ascii"))

        content_bytes = b"\n".join(stream_parts)
        content_id = next_id
        next_id += 1
        objects.append(
            (
                content_id,
                f"<< /Length {len(content_bytes)} >>\nstream\n".encode("ascii")
                + content_bytes
                + b"\nendstream",
            )
        )

        font_dict = " ".join(f"/{k} {v} 0 R" for k, v in font_refs.items())
        res_parts = [f"/Font << {font_dict} >>"]
        if xobj_refs:
            xobj_dict = " ".join(f"/{k} {v} 0 R" for k, v in xobj_refs.items())
            res_parts.append(f"/XObject << {xobj_dict} >>")

        page_id = next_id
        next_id += 1
        page_ids.append(page_id)
        objects.append(
            (
                page_id,
                (
                    f"<< /Type /Page /Parent {pages_id} 0 R "
                    f"/MediaBox [0 0 {spec.width:.0f} {spec.height:.0f}] "
                    f"/Resources << {' '.join(res_parts)} >> "
                    f"/Contents {content_id} 0 R >>"
                ).encode("ascii"),
            )
        )

    kids_str = " ".join(f"{pid} 0 R" for pid in page_ids)
    objects.append(
        (pages_id, f"<< /Type /Pages /Kids [{kids_str}] /Count {len(page_ids)} >>".encode())
    )
    objects.append((catalog_id, f"<< /Type /Catalog /Pages {pages_id} 0 R >>".encode()))

    info_id: int | None = None
    if creation_date is not None or title is not None:
        info_id = next_id
        next_id += 1
        entries: list[bytes] = []
        if title is not None:
            entries.append(b"/Title (" + _escape_pdf_literal(title.encode("latin-1")) + b")")
        if creation_date is not None:
            entries.append(
                b"/CreationDate (" + _escape_pdf_literal(creation_date.encode("ascii")) + b")"
            )
        objects.append((info_id, b"<< " + b" ".join(entries) + b" >>"))

    return _serialize_pdf(objects, catalog_id, info_id=info_id)
