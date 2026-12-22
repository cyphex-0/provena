from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from pathlib import Path

from provena.core.errors import (
    EncryptedOrCorruptedFileError,
    FileTooLargeError,
    TooManyFilesError,
    UnsupportedFileTypeError,
)
from provena.ingestion.validation import (
    MAX_HEADER_SNIFF_BYTES,
    build_safe_object_headers,
    probe_pdf_integrity,
    sanitize_filename,
    validate_batch_count,
    validate_extension_and_magic_bytes,
    validate_size_limit,
)

# Minimal valid 1-page PDF generated offline (ASCII-only, no external deps).
MINIMAL_VALID_PDF = (
    b"%PDF-1.4\n"
    b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n"
    b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n"
    b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] >> endobj\n"
    b"xref\n0 4\n0000000000 65535 f \n0000000009 00000 n \n"
    b"0000000058 00000 n \n0000000115 00000 n \n"
    b"trailer << /Size 4 /Root 1 0 R >>\nstartxref\n182\n%%EOF\n"
)

# Valid 1x1 PNG bytes.
MINIMAL_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15c4\x00\x00\x00\rIDATx\x9cc`\x00\x00\x00"
    b"\x02\x00\x01H\xaf\xa4q\x00\x00\x00\x00IEND\xaeB`\x82"
)


class TestSanitizeFilename:
    def test_strips_path_traversal_and_control_chars(self) -> None:
        raw = "../../etc/passwd\x00\x1f.pdf"
        cleaned = sanitize_filename(raw)
        assert "/" not in cleaned
        assert "\\" not in cleaned
        assert "\x00" not in cleaned
        assert cleaned.endswith(".pdf")

    def test_preserves_unicode_bengali_filename(self) -> None:
        raw = "বিআরপিডি_সার্কুলার_১৪.pdf"
        assert sanitize_filename(raw) == "বিআরপিডি_সার্কুলার_১৪.pdf"

    def test_rejects_empty_or_dots_only(self) -> None:
        with pytest.raises(UnsupportedFileTypeError):
            sanitize_filename("   ")
        with pytest.raises(UnsupportedFileTypeError):
            sanitize_filename("../../..")


class TestSafeObjectHeaders:
    def test_pdf_and_images_are_inline(self) -> None:
        pdf_headers = build_safe_object_headers("report.pdf", "digital")
        assert pdf_headers["Content-Type"] == "application/pdf"
        assert pdf_headers["Content-Disposition"].startswith("inline;")

        png_headers = build_safe_object_headers("chart.png", "image")
        assert png_headers["Content-Type"] == "image/png"
        assert png_headers["Content-Disposition"].startswith("inline;")

    def test_text_md_csv_are_attachment(self) -> None:
        md_headers = build_safe_object_headers("notes.md", "markdown")
        assert md_headers["Content-Type"] == "text/plain; charset=utf-8"
        assert md_headers["Content-Disposition"].startswith("attachment;")

        csv_headers = build_safe_object_headers("rates.csv", "csv")
        assert csv_headers["Content-Type"] == "text/csv; charset=utf-8"
        assert csv_headers["Content-Disposition"].startswith("attachment;")


class TestExtensionAndMagicBytes:
    def test_allows_valid_pdf_png_jpg_webp_md_txt_csv(self) -> None:
        assert validate_extension_and_magic_bytes("a.pdf", MINIMAL_VALID_PDF)[0] == "digital"
        assert validate_extension_and_magic_bytes("b.png", MINIMAL_PNG)[0] == "image"
        assert validate_extension_and_magic_bytes("c.jpg", b"\xff\xd8\xff\xe0\x00\x10JFIF")[0] == (
            "image"
        )
        assert validate_extension_and_magic_bytes("d.jpeg", b"\xff\xd8\xff\xe1")[0] == "image"
        assert validate_extension_and_magic_bytes("e.webp", b"RIFF\x24\x00\x00\x00WEBPVP8 ")[0] == (
            "image"
        )
        assert validate_extension_and_magic_bytes("f.md", b"# Hello\nworld")[0] == "markdown"
        assert validate_extension_and_magic_bytes("g.txt", b"plain text")[0] == "text"
        assert validate_extension_and_magic_bytes("h.csv", b"col1,col2\n1,2\n")[0] == "csv"

    def test_rejects_disallowed_extension(self) -> None:
        with pytest.raises(UnsupportedFileTypeError):
            validate_extension_and_magic_bytes("malware.exe", b"MZ\x90\x00")

    def test_rejects_spoofed_exe_renamed_to_pdf(self) -> None:
        with pytest.raises(UnsupportedFileTypeError):
            validate_extension_and_magic_bytes("fake.pdf", b"MZ\x90\x00\x03\x00\x00\x00")

    def test_rejects_binary_disguised_as_txt(self) -> None:
        with pytest.raises(UnsupportedFileTypeError):
            validate_extension_and_magic_bytes("binary.txt", b"\x00\x01\x02\x03" * 8)

    def test_sniff_bytes_constant_is_small(self) -> None:
        assert MAX_HEADER_SNIFF_BYTES <= 8192


class TestLimits:
    def test_rejects_oversized_file(self) -> None:
        with pytest.raises(FileTooLargeError):
            validate_size_limit(51 * 1024 * 1024, max_upload_size_mb=50)

    def test_accepts_exact_limit(self) -> None:
        validate_size_limit(50 * 1024 * 1024, max_upload_size_mb=50)

    def test_rejects_batch_over_limit(self) -> None:
        with pytest.raises(TooManyFilesError):
            validate_batch_count(11, max_files_per_batch=10)

    def test_accepts_batch_at_limit(self) -> None:
        validate_batch_count(10, max_files_per_batch=10)


class TestProbePdfIntegrity:
    @pytest.mark.asyncio
    async def test_valid_pdf_returns_page_count_and_uses_semaphore(self, tmp_path: Path) -> None:
        pdf_path = tmp_path / "valid.pdf"
        pdf_path.write_bytes(MINIMAL_VALID_PDF)
        sem = asyncio.Semaphore(1)
        page_count = await probe_pdf_integrity(pdf_path, semaphore=sem)
        assert page_count == 1
        # Semaphore must be released after probe completes.
        assert not sem.locked()

    @pytest.mark.asyncio
    async def test_corrupt_pdf_rejected_with_encrypted_or_corrupted_error(
        self, tmp_path: Path
    ) -> None:
        pdf_path = tmp_path / "corrupt.pdf"
        pdf_path.write_bytes(b"%PDF-1.4\nnot a real pdf structure at all")
        sem = asyncio.Semaphore(1)
        with pytest.raises(EncryptedOrCorruptedFileError):
            await probe_pdf_integrity(pdf_path, semaphore=sem)
        assert not sem.locked()
