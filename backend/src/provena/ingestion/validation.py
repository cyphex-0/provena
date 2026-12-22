from __future__ import annotations

import asyncio
import codecs
import hashlib
import os
import re
import tempfile
import threading
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Literal
from urllib.parse import quote

import pypdfium2  # type: ignore[import-untyped]
from sqlalchemy import select

from provena.core.errors import (
    EncryptedOrCorruptedFileError,
    FileTooLargeError,
    TooManyFilesError,
    UnsupportedFileTypeError,
)
from provena.db.models.document import Document

if TYPE_CHECKING:
    from collections.abc import AsyncIterator
    from uuid import UUID

    from sqlalchemy.ext.asyncio import AsyncSession

MAX_HEADER_SNIFF_BYTES = 4096
STREAM_CHUNK_SIZE = 65_536
ACTIVE_DOCUMENT_EXCLUDED_STATUSES: tuple[str, ...] = ("failed", "cancelled")

_CONTROL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]")
_HEADER_UNSAFE_ASCII_RE = re.compile(r'["\\;\r\n]')
_DRIVE_PREFIX_RE = re.compile(r"^[A-Za-z]:")
_MULTI_SPACE_RE = re.compile(r"\s+")
_MAX_FILENAME_LEN = 200
_MAX_EXT_LEN = 12
_WEBP_MIN_HEADER_BYTES = 12

_EXTENSION_TO_TYPE: dict[str, tuple[str, str, bool]] = {
    ".pdf": ("digital", "application/pdf", True),
    ".png": ("image", "image/png", True),
    ".jpg": ("image", "image/jpeg", True),
    ".jpeg": ("image", "image/jpeg", True),
    ".webp": ("image", "image/webp", True),
    ".md": ("markdown", "text/plain; charset=utf-8", False),
    ".txt": ("text", "text/plain; charset=utf-8", False),
    ".csv": ("csv", "text/csv; charset=utf-8", False),
}

_BINARY_SIGNATURES: tuple[bytes, ...] = (
    b"MZ",
    b"\x7fELF",
    b"%PDF-",
    b"\x89PNG\r\n\x1a\n",
    b"\xff\xd8\xff",
    b"PK\x03\x04",
    b"GIF8",
    b"BM",
    b"Rar!",
    b"7z\xbc\xaf",
    b"\x1f\x8b",
    b"RIFF",
)

# pypdfium2 is strictly NOT thread-safe even across distinct documents.
_PDFIUM_LOCK = threading.Lock()


@dataclass(frozen=True)
class DedupCheckResult:
    """Result of checking SHA-256 duplicate and same-filename conflict against active docs."""

    status: Literal["ok", "duplicate_skip", "version_conflict"]
    matched_document_id: UUID | None = None
    matched_filename: str | None = None


def sanitize_filename(raw_filename: str) -> str:
    """Strip control chars and path separators while preserving Unicode safely."""
    if not raw_filename:
        msg = "Filename must not be empty."
        raise UnsupportedFileTypeError(msg)

    normalized = unicodedata.normalize("NFC", raw_filename)
    without_ctrl = _CONTROL_CHAR_RE.sub("", normalized)
    # Strip any directory segments across POSIX and Windows separators.
    leaf = without_ctrl.replace("\\", "/").rsplit("/", maxsplit=1)[-1]
    leaf = _DRIVE_PREFIX_RE.sub("", leaf)
    leaf = _MULTI_SPACE_RE.sub(" ", leaf).strip().strip(".")
    if not leaf or leaf in {".", ".."}:
        msg = "Filename is empty or contains only traversal characters."
        raise UnsupportedFileTypeError(msg)

    if len(leaf) > _MAX_FILENAME_LEN:
        stem, dot, ext = leaf.rpartition(".")
        if dot and len(ext) <= _MAX_EXT_LEN:
            keep = _MAX_FILENAME_LEN - len(ext) - 1
            leaf = f"{stem[:keep]}.{ext}"
        else:
            leaf = leaf[:_MAX_FILENAME_LEN]
    return leaf


def get_extension(filename: str) -> str:
    """Return lowercased file extension including the leading dot, or empty string."""
    _, dot, ext = filename.rpartition(".")
    if not dot or not ext:
        return ""
    return f".{ext.lower()}"


def validate_extension(filename: str) -> tuple[str, str]:
    """Validate that ``filename`` uses an allow-listed extension.

    Returns ``(doc_type, safe_content_type)``.
    """
    sanitized = sanitize_filename(filename)
    ext = get_extension(sanitized)
    spec = _EXTENSION_TO_TYPE.get(ext)
    if spec is None:
        msg = f"Unsupported file extension: '{ext or 'none'}'."
        raise UnsupportedFileTypeError(msg)
    return spec[0], spec[1]


def build_safe_object_headers(filename: str, doc_type: str | None = None) -> dict[str, str]:
    """Return safe Content-Type and Content-Disposition headers to set at PUT time.

    PDF and image files are served ``inline``; text/markdown/CSV are served ``attachment``.
    """
    ext = get_extension(filename)
    spec = _EXTENSION_TO_TYPE.get(ext)
    if spec is None:
        if doc_type == "csv":
            content_type, inline = "text/csv; charset=utf-8", False
        elif doc_type in {"markdown", "text"}:
            content_type, inline = "text/plain; charset=utf-8", False
        elif doc_type == "image":
            content_type, inline = "image/png", True
        else:
            content_type, inline = "application/pdf", True
    else:
        _, content_type, inline = spec

    disposition_mode = "inline" if inline else "attachment"
    ascii_raw = filename.encode("ascii", errors="ignore").decode("ascii")
    ascii_safe = _HEADER_UNSAFE_ASCII_RE.sub("_", ascii_raw).strip()
    ascii_stem = ascii_safe.rpartition(".")[0] if "." in ascii_safe else ascii_safe
    if not ascii_stem.strip(" ._"):
        ascii_safe = f"document{ext or ''}"
    utf8_encoded = quote(filename, safe="")
    content_disposition = (
        f"{disposition_mode}; filename=\"{ascii_safe}\"; filename*=UTF-8''{utf8_encoded}"
    )
    return {
        "Content-Type": content_type,
        "Content-Disposition": content_disposition,
    }


def validate_extension_and_magic_bytes(  # noqa: C901, PLR0912
    filename: str,
    header_bytes: bytes,
    *,
    is_truncated: bool = False,
) -> tuple[str, str]:
    """Validate allowed extension and header magic bytes.

    When ``is_truncated`` is True (i.e. file exceeds ``MAX_HEADER_SNIFF_BYTES``),
    text/markdown/CSV UTF-8 decoding uses an incremental decoder with ``final=False``
    so multi-byte UTF-8 characters (e.g. Bengali) split at the sniff boundary are
    never falsely rejected.

    Returns ``(doc_type, safe_content_type)``.
    """
    doc_type, content_type = validate_extension(filename)
    ext = get_extension(sanitize_filename(filename))
    if not header_bytes:
        msg = "Uploaded file is empty."
        raise UnsupportedFileTypeError(msg)

    if ext == ".pdf":
        if not header_bytes.startswith(b"%PDF-"):
            msg = "File content does not match PDF magic bytes."
            raise UnsupportedFileTypeError(msg)
    elif ext == ".png":
        if not header_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
            msg = "File content does not match PNG magic bytes."
            raise UnsupportedFileTypeError(msg)
    elif ext in {".jpg", ".jpeg"}:
        if not header_bytes.startswith(b"\xff\xd8\xff"):
            msg = "File content does not match JPEG magic bytes."
            raise UnsupportedFileTypeError(msg)
    elif ext == ".webp":
        if (
            len(header_bytes) < _WEBP_MIN_HEADER_BYTES
            or not header_bytes.startswith(b"RIFF")
            or header_bytes[8:12] != b"WEBP"
        ):
            msg = "File content does not match WebP magic bytes."
            raise UnsupportedFileTypeError(msg)
    elif ext in {".md", ".txt", ".csv"}:
        if any(header_bytes.startswith(sig) for sig in _BINARY_SIGNATURES):
            msg = "Binary content is not allowed for text/markdown/CSV uploads."
            raise UnsupportedFileTypeError(msg)
        if b"\x00" in header_bytes:
            msg = "Binary NUL bytes are not allowed in text/markdown/CSV uploads."
            raise UnsupportedFileTypeError(msg)
        try:
            decoder = codecs.getincrementaldecoder("utf-8-sig")(errors="strict")
            decoder.decode(header_bytes, final=not is_truncated)
        except UnicodeDecodeError as exc:
            msg = "Text/markdown/CSV uploads must be valid UTF-8."
            raise UnsupportedFileTypeError(msg) from exc

    return doc_type, content_type


def validate_size_limit(size_bytes: int, *, max_upload_size_mb: int) -> None:
    """Enforce streaming upload size cap in bytes."""
    if size_bytes <= 0:
        msg = "Uploaded file must not be empty."
        raise UnsupportedFileTypeError(msg)
    max_bytes = max_upload_size_mb * 1024 * 1024
    if size_bytes > max_bytes:
        msg = f"File exceeds maximum allowed size of {max_upload_size_mb} MB."
        raise FileTooLargeError(msg)


def validate_batch_count(count: int, *, max_files_per_batch: int) -> None:
    """Enforce maximum number of files per upload batch."""
    if count > max_files_per_batch:
        msg = f"Upload batch exceeds maximum of {max_files_per_batch} files."
        raise TooManyFilesError(msg)


def _probe_pdf_sync(pdf_path: Path) -> int:
    """Synchronously open and validate a PDF from disk under the global PDFium lock."""
    with _PDFIUM_LOCK:
        doc: pypdfium2.PdfDocument | None = None
        try:
            doc = pypdfium2.PdfDocument(str(pdf_path))
            page_count = len(doc)
            if page_count <= 0:
                msg = "PDF contains no readable pages."
                raise EncryptedOrCorruptedFileError(msg)  # noqa: TRY301
        except EncryptedOrCorruptedFileError:
            raise
        except Exception as exc:
            msg = "Cannot read encrypted/corrupted PDF file."
            raise EncryptedOrCorruptedFileError(msg) from exc
        else:
            return page_count
        finally:
            if doc is not None:
                doc.close()


async def probe_pdf_integrity(
    pdf_path: Path,
    *,
    semaphore: asyncio.Semaphore,
) -> int:
    """Probe PDF encryption/corruption from a disk path under the shared heavy-task semaphore."""
    async with semaphore:
        return await asyncio.to_thread(_probe_pdf_sync, pdf_path)


async def stream_to_temp_file(
    chunks: AsyncIterator[bytes],
    *,
    max_upload_size_mb: int,
) -> tuple[Path, int, str, bytes]:
    """Stream chunks into a disk-backed temp file while computing size, SHA-256, and header.

    Caller is responsible for unlinking the returned ``Path`` in a ``finally:`` block.
    """
    fd, raw_path = tempfile.mkstemp(prefix="provena-upload-")
    tmp_path = Path(raw_path)
    handle = os.fdopen(fd, "wb")
    hasher = hashlib.sha256()
    total = 0
    header = bytearray()
    max_bytes = max_upload_size_mb * 1024 * 1024

    try:
        async for chunk in chunks:
            if not chunk:
                continue
            total += len(chunk)
            if total > max_bytes:
                msg = f"File exceeds maximum allowed size of {max_upload_size_mb} MB."
                raise FileTooLargeError(msg)  # noqa: TRY301
            hasher.update(chunk)
            if len(header) < MAX_HEADER_SNIFF_BYTES:
                need = MAX_HEADER_SNIFF_BYTES - len(header)
                header.extend(chunk[:need])
            await asyncio.to_thread(handle.write, chunk)
        await asyncio.to_thread(handle.flush)
    except BaseException:
        handle.close()
        await asyncio.to_thread(tmp_path.unlink, missing_ok=True)
        raise
    else:
        handle.close()
        return tmp_path, total, hasher.hexdigest(), bytes(header)


async def check_duplicate_or_conflict(
    db: AsyncSession,
    *,
    workspace_id: UUID,
    sanitized_filename: str,
    content_sha256: str | None,
) -> DedupCheckResult:
    """Check active workspace documents for exact SHA-256 duplicate or filename conflict.

    Scoped strictly to ``status NOT IN ('failed', 'cancelled')`` so failed/cancelled uploads
    can be retried cleanly (matching ``uq_documents_active_workspace_sha256``).
    """
    if content_sha256:
        dup_stmt = (
            select(Document.id, Document.sanitized_filename)
            .where(
                Document.workspace_id == workspace_id,
                Document.content_sha256 == content_sha256,
                Document.status.notin_(ACTIVE_DOCUMENT_EXCLUDED_STATUSES),
            )
            .limit(1)
        )
        dup_row = (await db.execute(dup_stmt)).first()
        if dup_row is not None:
            return DedupCheckResult(
                status="duplicate_skip",
                matched_document_id=dup_row[0],
                matched_filename=dup_row[1],
            )

    conflict_stmt = (
        select(Document.id, Document.sanitized_filename)
        .where(
            Document.workspace_id == workspace_id,
            Document.sanitized_filename == sanitized_filename,
            Document.status.notin_(ACTIVE_DOCUMENT_EXCLUDED_STATUSES),
        )
        .order_by(Document.created_at.desc())
        .limit(1)
    )
    conflict_row = (await db.execute(conflict_stmt)).first()
    if conflict_row is not None:
        return DedupCheckResult(
            status="version_conflict",
            matched_document_id=conflict_row[0],
            matched_filename=conflict_row[1],
        )

    return DedupCheckResult(status="ok")
