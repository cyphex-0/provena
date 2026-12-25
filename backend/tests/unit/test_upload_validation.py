from __future__ import annotations

import asyncio
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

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
    stream_to_temp_file,
    validate_batch_count,
    validate_extension,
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

# Minimal PDF carrying a Standard /Encrypt dictionary (rejected by PDFium as password-protected).
ENCRYPTED_PDF = (
    b"%PDF-1.4\n"
    b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n"
    b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n"
    b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] >> endobj\n"
    b"4 0 obj << /Filter /Standard /V 1 /R 2 /O (abc) /U (def) /P -4 >> endobj\n"
    b"trailer << /Size 5 /Root 1 0 R /Encrypt 4 0 R >>\n%%EOF\n"
)

# Valid 1x1 PNG bytes.
MINIMAL_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15c4\x00\x00\x00\rIDATx\x9cc`\x00\x00\x00"
    b"\x02\x00\x01H\xaf\xa4q\x00\x00\x00\x00IEND\xaeB`\x82"
)


class TestSanitizeFilename:
    def test_strips_path_traversal_and_control_chars(self) -> None:
        raw = "../../etc/passwd\x00\x1f\u202e.pdf"
        cleaned = sanitize_filename(raw)
        assert "/" not in cleaned
        assert "\\" not in cleaned
        assert "\x00" not in cleaned
        assert "\u202e" not in cleaned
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

    def test_bengali_filename_uses_safe_ascii_fallback_and_rfc5987(self) -> None:
        headers = build_safe_object_headers("বিআরপিডি.pdf", "digital")
        disp = headers["Content-Disposition"]
        assert 'filename="document.pdf"' in disp
        assert "filename*=UTF-8''" in disp
        assert "\r" not in disp
        assert "\n" not in disp

    def test_header_injection_characters_scrubbed(self) -> None:
        headers = build_safe_object_headers('evil";X=1\r\n.pdf', "digital")
        disp = headers["Content-Disposition"]
        assert "\r" not in disp
        assert "\n" not in disp
        ascii_part = disp.split('filename="', maxsplit=1)[1].split('"', maxsplit=1)[0]
        assert ";" not in ascii_part
        assert '"' not in ascii_part


class TestVerifyStoredObjectHeaders:
    def test_missing_content_disposition_allowed_when_content_type_valid(self) -> None:
        from provena.api.v1.documents import _verify_stored_object_headers  # noqa: PLC0415
        from provena.storage.base import ObjectMetadata  # noqa: PLC0415

        expected = build_safe_object_headers("report.pdf", "digital")
        meta_none = ObjectMetadata(
            key="workspaces/ws/documents/doc/report.pdf",
            size_bytes=128,
            content_type=expected["Content-Type"],
            content_disposition=None,
        )
        _verify_stored_object_headers(meta_none, expected)

        meta_empty = ObjectMetadata(
            key="workspaces/ws/documents/doc/report.pdf",
            size_bytes=128,
            content_type=expected["Content-Type"],
            content_disposition="   ",
        )
        _verify_stored_object_headers(meta_empty, expected)

    def test_unsafe_content_disposition_or_bad_content_type_rejected_422(self) -> None:
        from provena.api.v1.documents import _verify_stored_object_headers  # noqa: PLC0415
        from provena.core.errors import ProvenaValidationError  # noqa: PLC0415
        from provena.storage.base import ObjectMetadata  # noqa: PLC0415

        md_expected = build_safe_object_headers("notes.md", "markdown")
        bad_inline = ObjectMetadata(
            key="workspaces/ws/documents/doc/notes.md",
            size_bytes=64,
            content_type=md_expected["Content-Type"],
            content_disposition="inline; filename=x.html",
        )
        with pytest.raises(ProvenaValidationError) as exc_cd:
            _verify_stored_object_headers(bad_inline, md_expected)
        assert exc_cd.value.status_code == 422

        pdf_expected = build_safe_object_headers("report.pdf", "digital")
        bad_ct = ObjectMetadata(
            key="workspaces/ws/documents/doc/report.pdf",
            size_bytes=64,
            content_type="text/html",
            content_disposition=None,
        )
        with pytest.raises(ProvenaValidationError) as exc_ct:
            _verify_stored_object_headers(bad_ct, pdf_expected)
        assert exc_ct.value.status_code == 422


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

    def test_validate_extension_rejects_disallowed_extension(self) -> None:
        with pytest.raises(UnsupportedFileTypeError):
            validate_extension("malware.exe")
        with pytest.raises(UnsupportedFileTypeError):
            validate_extension("archive.zip")

    def test_rejects_spoofed_exe_renamed_to_pdf(self) -> None:
        with pytest.raises(UnsupportedFileTypeError):
            validate_extension_and_magic_bytes("fake.pdf", b"MZ\x90\x00\x03\x00\x00\x00")

    def test_rejects_binary_and_image_headers_disguised_as_txt(self) -> None:
        for spoof in (
            b"\x00\x01\x02\x03" * 8,
            b"GIF89a\x01\x00\x01\x00",
            b"BM\x36\x00\x00\x00",
            b"\x1f\x8b\x08\x00",
            b"RIFF\x24\x00\x00\x00WEBP",
        ):
            with pytest.raises(UnsupportedFileTypeError):
                validate_extension_and_magic_bytes("spoof.txt", spoof)

    def test_truncated_bengali_utf8_at_sniff_boundary_is_accepted(self) -> None:
        # Construct a header ending in the first 2 bytes of a 3-byte Bengali codepoint.
        split_header = b"a" * (MAX_HEADER_SNIFF_BYTES - 2) + "ক".encode()[:2]
        assert len(split_header) == MAX_HEADER_SNIFF_BYTES
        doc_type, mime = validate_extension_and_magic_bytes(
            "bangla.md", split_header, is_truncated=True
        )
        assert doc_type == "markdown"
        assert mime == "text/plain; charset=utf-8"

        # Untruncated invalid trailing UTF-8 must still fail closed.
        with pytest.raises(UnsupportedFileTypeError):
            validate_extension_and_magic_bytes("bangla.md", split_header, is_truncated=False)

    def test_invalid_utf8_in_middle_of_truncated_text_rejected(self) -> None:
        bad = b"hello\xffworld" + b"a" * MAX_HEADER_SNIFF_BYTES
        with pytest.raises(UnsupportedFileTypeError):
            validate_extension_and_magic_bytes("bad.txt", bad, is_truncated=True)

    def test_sniff_bytes_constant_is_small(self) -> None:
        assert MAX_HEADER_SNIFF_BYTES <= 8192


class TestLimitsAndStreaming:
    def test_rejects_zero_and_oversized_file(self) -> None:
        with pytest.raises(UnsupportedFileTypeError):
            validate_size_limit(0, max_upload_size_mb=50)
        with pytest.raises(FileTooLargeError):
            validate_size_limit(51 * 1024 * 1024, max_upload_size_mb=50)

    def test_accepts_exact_limit(self) -> None:
        validate_size_limit(50 * 1024 * 1024, max_upload_size_mb=50)

    def test_rejects_batch_over_limit(self) -> None:
        with pytest.raises(TooManyFilesError):
            validate_batch_count(11, max_files_per_batch=10)

    def test_accepts_batch_at_limit(self) -> None:
        validate_batch_count(10, max_files_per_batch=10)

    @pytest.mark.asyncio
    async def test_stream_to_temp_file_rejects_oversized_and_unlinks(self) -> None:
        async def _big_stream() -> AsyncIterator[bytes]:
            chunk = b"x" * 256_000
            for _ in range(5):  # 1.28 MB > 1 MB cap
                yield chunk

        temp_dir = Path(tempfile.gettempdir())
        before = set(await asyncio.to_thread(lambda: list(temp_dir.glob("provena-upload-*"))))
        with pytest.raises(FileTooLargeError):
            await stream_to_temp_file(_big_stream(), max_upload_size_mb=1)
        after = set(await asyncio.to_thread(lambda: list(temp_dir.glob("provena-upload-*"))))
        assert after == before


class TestProbePdfIntegrity:
    @pytest.mark.asyncio
    async def test_valid_pdf_returns_page_count_and_uses_semaphore(self, tmp_path: Path) -> None:
        pdf_path = tmp_path / "valid.pdf"
        pdf_path.write_bytes(MINIMAL_VALID_PDF)
        sem = asyncio.Semaphore(1)
        page_count = await probe_pdf_integrity(pdf_path, semaphore=sem)
        assert page_count == 1
        assert not sem.locked()

    @pytest.mark.asyncio
    async def test_corrupt_and_encrypted_pdfs_rejected_and_release_semaphore(
        self, tmp_path: Path
    ) -> None:
        sem = asyncio.Semaphore(1)
        for name, content in (
            ("corrupt.pdf", b"%PDF-1.4\nnot a real pdf structure at all"),
            ("encrypted.pdf", ENCRYPTED_PDF),
        ):
            pdf_path = tmp_path / name
            pdf_path.write_bytes(content)
            with pytest.raises(EncryptedOrCorruptedFileError):
                await probe_pdf_integrity(pdf_path, semaphore=sem)
            assert not sem.locked()
