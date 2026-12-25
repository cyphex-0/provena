"""Generate deterministic binary/text E2E fixtures into a gitignored directory.

Invoked via backend/.venv Python during P31 Playwright setup so zero large PDF/PNG
artifacts are committed to Git.
"""

from __future__ import annotations

import io
import sys
from pathlib import Path

from PIL import Image, ImageDraw

# Reuse the repository's battle-tested pure-Python PDF 1.4 builder.
_TESTS_ROOT = Path(__file__).resolve().parents[1]
if str(_TESTS_ROOT) not in sys.path:
    sys.path.insert(0, str(_TESTS_ROOT))

from unit._pdf_factory import (  # noqa: E402
    ImageSpec,
    PageSpec,
    TableSpec,
    TextLineSpec,
    build_synthetic_pdf,
)


def _high_contrast_table_rgb(width: int, height: int) -> bytes:
    """Crisp high-variance RGB bytes so Laplacian blur check marks page sharp."""
    out = bytearray(width * height * 3)
    idx = 0
    for y in range(height):
        for x in range(width):
            is_ink = ((y % 8) < 2) or ((x % 12) < 2)
            val = 20 if is_ink else 245
            out[idx] = val
            out[idx + 1] = val
            out[idx + 2] = val
            idx += 3
    return bytes(out)


def _blurry_flat_rgb(width: int, height: int) -> bytes:
    """Smooth low-contrast RGB bytes guaranteed to fail blur threshold (is_blurry=True)."""
    out = bytearray(width * height * 3)
    idx = 0
    for y in range(height):
        val = 190 + (y % 6)
        for _ in range(width):
            out[idx] = val
            out[idx + 1] = val
            out[idx + 2] = val
            idx += 3
    return bytes(out)


def _build_encrypted_pdf_bytes() -> bytes:
    """Minimal structurally valid PDF carrying an /Encrypt trailer dict."""
    return (
        b"%PDF-1.4\n"
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n"
        b"2 0 obj\n<< /Type /Pages /Kids [] /Count 0 >>\nendobj\n"
        b"3 0 obj\n<< /Filter /Standard /V 1 /R 2 /O (01234567890123456789012345678901) "
        b"/U (01234567890123456789012345678901) /P -4 >>\nendobj\n"
        b"xref\n0 4\n"
        b"0000000000 65535 f \n"
        b"0000000009 00000 n \n"
        b"0000000058 00000 n \n"
        b"0000000115 00000 n \n"
        b"trailer << /Size 4 /Root 1 0 R /Encrypt 3 0 R >>\n"
        b"startxref\n252\n%%EOF\n"
    )


def _make_blurry_png_bytes() -> bytes:
    img = Image.new("RGB", (600, 800), color=(205, 205, 205))
    draw = ImageDraw.Draw(img)
    # Soft very low-contrast band — Laplacian variance stays near zero.
    draw.rectangle((40, 120, 560, 220), fill=(198, 198, 198))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _build_mixed_52_pages_pdf() -> bytes:
    pages: list[PageSpec] = []
    header = "PROVENA E2E BANKING COMPENDIUM"
    footer = "Internal Policy Reference"
    for p in range(1, 53):
        if p == 2:
            # Scanned chart page -> Vision + chart_crop asset.
            pages.append(
                PageSpec(
                    images=(
                        ImageSpec(
                            x=36.0,
                            y=80.0,
                            width=540.0,
                            height=620.0,
                            pixel_w=120,
                            pixel_h=120,
                            rgb_bytes=_high_contrast_table_rgb(120, 120),
                        ),
                    )
                )
            )
        elif p in {3, 4}:
            # Multi-page ruled table -> pdfplumber + cross-page stitching.
            rows = (
                ("Facility Tier", "Standard Rate", "Women-Owned", "Max Cap"),
                ("Micro SME", "10.75%", "8.75%", "BDT 10 lakh")
                if p == 3
                else ("Medium Enterprise", "12.00%", "9.50%", "BDT 150 lakh"),
                ("Small Enterprise", "11.50%", "9.00%", "BDT 50 lakh")
                if p == 3
                else ("Women Waiver", "9.00%", "8.50%", "BDT 25 lakh"),
            )
            pages.append(
                PageSpec(
                    lines=(
                        TextLineSpec(x=48.0, y=755.0, text=header),
                        TextLineSpec(x=48.0, y=32.0, text=footer),
                    ),
                    tables=(
                        TableSpec(
                            x=48.0,
                            top_y=700.0,
                            col_widths=(140.0, 110.0, 110.0, 120.0),
                            row_height=24.0,
                            rows=rows,
                        ),
                    ),
                )
            )
        elif p == 5:
            # Truly blank page -> skipped_blank.
            pages.append(PageSpec())
        elif p == 14:
            # Blurry scanned page -> Vision + low_ocr_confidence=True.
            pages.append(
                PageSpec(
                    images=(
                        ImageSpec(
                            x=36.0,
                            y=80.0,
                            width=540.0,
                            height=620.0,
                            pixel_w=120,
                            pixel_h=120,
                            rgb_bytes=_blurry_flat_rgb(120, 120),
                        ),
                    )
                )
            )
        elif p == 18:
            # Sharp scanned page -> Vision (transient 500 injected on attempt 1).
            pages.append(
                PageSpec(
                    images=(
                        ImageSpec(
                            x=36.0,
                            y=80.0,
                            width=540.0,
                            height=620.0,
                            pixel_w=120,
                            pixel_h=120,
                            rgb_bytes=_high_contrast_table_rgb(120, 120),
                        ),
                    )
                )
            )
        elif p == 52:
            # Legacy Bijoy ANSI font -> triage_reason=bijoy_broken_cmap -> Vision.
            pages.append(
                PageSpec(
                    custom_fonts={"FB": "SutonnyMJ"},
                    lines=(
                        TextLineSpec(
                            x=48.0,
                            y=700.0,
                            text="evsjv e¨vsK mvKz©jvi cÖwZ ‡Kvb AvBb ZvwiL",
                            font_key="FB",
                        ),
                    ),
                )
            )
        else:
            pages.append(
                PageSpec(
                    lines=(
                        TextLineSpec(x=48.0, y=755.0, text=header),
                        TextLineSpec(
                            x=48.0,
                            y=700.0,
                            text=f"Section {p}.1: SME Policy Compendium Clause",
                        ),
                        TextLineSpec(
                            x=48.0,
                            y=675.0,
                            text=(
                                f"Page {p} covers compliance rules, BRPD-14 alignment, "
                                "and quarterly review requirements for scheduled banks."
                            ),
                        ),
                        TextLineSpec(x=48.0, y=32.0, text=footer),
                    )
                )
            )
    return build_synthetic_pdf(
        pages,
        creation_date="D:20250201120000Z",
        title="Provena Mixed 52-Page Compendium",
    )


def _build_bijoy_notice_pdf() -> bytes:
    return build_synthetic_pdf(
        [
            PageSpec(
                custom_fonts={"FB": "SutonnyMJ"},
                lines=(
                    TextLineSpec(
                        x=48.0,
                        y=700.0,
                        text="evsjv e¨vsK BRPD-14 mvKz©jvi cÖwZ ‡Kvb AvBb m¤úwK©Z ZvwiL",
                        font_key="FB",
                    ),
                ),
            )
        ],
        creation_date="D:20250205120000Z",
        title="BRPD-14 Legacy Bijoy Notice",
    )


def _build_three_doc_pack(pack_dir: Path) -> None:
    pack_dir.mkdir(parents=True, exist_ok=True)
    policy_2023 = build_synthetic_pdf(
        [
            PageSpec(
                lines=(
                    TextLineSpec(x=48.0, y=720.0, text="SME Loan Policy 2023 (POL-SME-2023-01)"),
                    TextLineSpec(x=48.0, y=695.0, text="Effective Date: 2023-03-15"),
                    TextLineSpec(
                        x=48.0,
                        y=660.0,
                        text="Maximum unsecured Small Enterprise ceiling is BDT 50 lakh.",
                    ),
                    TextLineSpec(
                        x=48.0,
                        y=635.0,
                        text="Standard interest rate ceiling is 11.50% per annum.",
                    ),
                    TextLineSpec(
                        x=48.0,
                        y=610.0,
                        text="See Annexure-B (Annexure_B_Interest_Rates_2024.pdf) for rate tables.",
                    ),
                )
            ),
            PageSpec(
                lines=(
                    TextLineSpec(x=48.0, y=720.0, text="Section 4.2: Women-Owned Enterprise"),
                    TextLineSpec(
                        x=48.0,
                        y=690.0,
                        text="Concessional interest rate: 9.00% per annum.",
                    ),
                    TextLineSpec(
                        x=48.0,
                        y=665.0,
                        text="Minimum operating history: 24 months with clean CIB.",
                    ),
                    TextLineSpec(
                        x=48.0,
                        y=640.0,
                        text="Collateral requirement for Standard SME loans: 100% security.",
                    ),
                )
            ),
        ],
        creation_date="D:20230315090000Z",
        title="SME Loan Policy 2023",
    )
    (pack_dir / "SME_Loan_Policy_2023.pdf").write_bytes(policy_2023)

    annexure_b = build_synthetic_pdf(
        [
            PageSpec(
                images=(
                    ImageSpec(
                        x=36.0,
                        y=80.0,
                        width=540.0,
                        height=620.0,
                        pixel_w=120,
                        pixel_h=120,
                        rgb_bytes=_high_contrast_table_rgb(120, 120),
                    ),
                )
            )
        ],
        creation_date="D:20240110090000Z",
        title="Annexure B Interest Rates 2024",
    )
    (pack_dir / "Annexure_B_Interest_Rates_2024.pdf").write_bytes(annexure_b)

    circular_2025 = build_synthetic_pdf(
        [
            PageSpec(
                lines=(
                    TextLineSpec(
                        x=48.0, y=720.0, text="Bangladesh Bank BRPD Circular 14 (BRPD-14)"
                    ),
                    TextLineSpec(x=48.0, y=695.0, text="Effective Date: 2025-02-01"),
                    TextLineSpec(
                        x=48.0,
                        y=660.0,
                        text="Supersedes POL-SME-2023-01 (SME Loan Policy 2023).",
                    ),
                    TextLineSpec(
                        x=48.0,
                        y=635.0,
                        text="Revised Small Enterprise unsecured ceiling: BDT 75 lakh.",
                    ),
                    TextLineSpec(
                        x=48.0,
                        y=610.0,
                        text="Revised standard interest rate ceiling: 12.25% per annum.",
                    ),
                )
            ),
            PageSpec(
                lines=(
                    TextLineSpec(x=48.0, y=720.0, text="Section 3: Women-Owned SME Update"),
                    TextLineSpec(
                        x=48.0,
                        y=690.0,
                        text="Women-owned concessional rate reduced to 8.50% per annum.",
                    ),
                    TextLineSpec(
                        x=48.0,
                        y=665.0,
                        text="Minimum operating history reduced to 18 months.",
                    ),
                    TextLineSpec(
                        x=48.0,
                        y=640.0,
                        text="Collateral waiver applies up to BDT 25 lakh for women-owned SMEs.",
                    ),
                )
            ),
        ],
        creation_date="D:20250201090000Z",
        title="BRPD Circular 14 2025",
    )
    (pack_dir / "BRPD_Circular_14_2025.pdf").write_bytes(circular_2025)


def generate_all(output_dir: Path) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "mixed_52_pages.pdf").write_bytes(_build_mixed_52_pages_pdf())
    bijoy_bytes = _build_bijoy_notice_pdf()
    (output_dir / "bilingual_bijoy_notice.pdf").write_bytes(bijoy_bytes)
    (output_dir / "duplicate_notice.pdf").write_bytes(bijoy_bytes)
    (output_dir / "encrypted_bad.pdf").write_bytes(_build_encrypted_pdf_bytes())
    (output_dir / "corrupted_bad.pdf").write_bytes(b"%PDF-1.4\n%corrupted-truncated-xref\n")
    (output_dir / "blurry_scan.png").write_bytes(_make_blurry_png_bytes())

    (output_dir / "payment_api_docs.md").write_text(
        "# Payment Gateway API Runbook\n\n"
        "## Error Code `ERR_409_IDEMPOTENCY`\n\n"
        "Thrown by `checkout-ledger-service` when a duplicate `Idempotency-Key` header "
        "arrives with a different request payload. Rollback mitigation: replay the cached "
        "settlement receipt or expire the stale lock after 90 seconds.\n\n"
        "See also circular `BRPD-14` for settlement SLA caps.\n",
        encoding="utf-8",
    )

    conflict_v2 = output_dir / "conflict_v2"
    conflict_v2.mkdir(parents=True, exist_ok=True)
    (conflict_v2 / "payment_api_docs.md").write_text(
        "# Payment Gateway API Runbook — v2 Updated\n\n"
        "## Error Code `ERR_409_IDEMPOTENCY`\n\n"
        "Updated 2025 policy: lock expiry increased from 90 seconds to **180 seconds**.\n",
        encoding="utf-8",
    )

    conflict_v3 = output_dir / "conflict_v3"
    conflict_v3.mkdir(parents=True, exist_ok=True)
    (conflict_v3 / "payment_api_docs.md").write_text(
        "# Payment Gateway API Runbook — v3 Superseding\n\n"
        "## Error Code `ERR_409_IDEMPOTENCY`\n\n"
        "Supersedes prior runbooks: lock expiry set to **240 seconds**.\n",
        encoding="utf-8",
    )

    (output_dir / "rates_table.csv").write_text(
        "Facility Tier,Standard Rate,Women-Owned Rate,Max Cap\n"
        "Micro SME,10.75%,8.75%,BDT 10 lakh\n"
        "Small Enterprise,12.25%,8.50%,BDT 75 lakh\n"
        "Medium Enterprise,12.00%,9.50%,BDT 150 lakh\n",
        encoding="utf-8",
    )

    _build_three_doc_pack(output_dir / "three_doc_pack")


def main() -> None:
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("p31-fixtures")
    generate_all(target)
    sys.stdout.write(f"P31 fixtures generated in {target}\n")


if __name__ == "__main__":
    main()
