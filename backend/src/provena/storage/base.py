from __future__ import annotations

import re
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import TYPE_CHECKING, BinaryIO

if TYPE_CHECKING:
    from provena.core.config import Settings

DEFAULT_STREAM_CHUNK_SIZE = 65_536
_DRIVE_PREFIX_RE = re.compile(r"^[A-Za-z]:")
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f]")

StreamData = AsyncIterator[bytes] | BinaryIO


@dataclass(frozen=True)
class ObjectMetadata:
    """Stored object metadata returned by put_stream and head."""

    key: str
    size_bytes: int
    content_type: str | None
    content_disposition: str | None
    etag: str | None = None


@dataclass(frozen=True)
class PresignedUpload:
    """Presigned S3 PUT contract including headers the client must forward verbatim."""

    url: str
    storage_key: str
    expires_in: int
    headers: dict[str, str]


@dataclass(frozen=True)
class PresignedDownload:
    """Presigned S3 GET payload returned by JSON URL-minting endpoints."""

    url: str
    expires_in: int
    content_type: str | None


def validate_storage_key(key: str) -> str:
    """Validate a relative POSIX object key, rejecting traversal and unsafe characters."""
    if not key or not key.strip():
        msg = "Invalid storage key: key must not be empty."
        raise ValueError(msg)
    if key != key.strip():
        msg = "Invalid storage key: leading or trailing whitespace is forbidden."
        raise ValueError(msg)
    if _CONTROL_CHAR_RE.search(key):
        msg = "Invalid storage key: control characters are forbidden."
        raise ValueError(msg)
    if "\\" in key:
        msg = "Invalid storage key: backslashes are forbidden (path traversal defense)."
        raise ValueError(msg)
    if key.startswith("/"):
        msg = "Invalid storage key: absolute paths are forbidden."
        raise ValueError(msg)
    if _DRIVE_PREFIX_RE.match(key):
        msg = "Invalid storage key: drive prefixes are forbidden."
        raise ValueError(msg)

    segments = key.split("/")
    for segment in segments:
        if not segment or segment in {".", ".."}:
            msg = f"Invalid storage key: unsafe path segment detected in {key!r}."
            raise ValueError(msg)
    return key


def validate_storage_prefix(prefix: str) -> str:
    """Validate a directory-scoped object prefix requiring a trailing slash."""
    if not prefix or not prefix.strip():
        msg = "Invalid storage prefix: prefix must not be empty."
        raise ValueError(msg)
    if not prefix.endswith("/"):
        msg = "Invalid storage prefix: prefix must end with '/' to avoid sibling collisions."
        raise ValueError(msg)
    trimmed = prefix[:-1]
    if not trimmed:
        msg = "Invalid storage prefix: root prefix '/' is forbidden."
        raise ValueError(msg)
    try:
        validate_storage_key(trimmed)
    except ValueError as exc:
        msg = f"Invalid storage prefix: {exc}"
        raise ValueError(msg) from exc
    return prefix


def validate_presign_ttl(expires_in: int) -> int:
    """Reject non-positive or boolean presign lifetimes."""
    if isinstance(expires_in, bool) or not isinstance(expires_in, int) or expires_in <= 0:
        msg = "expires_in must be a positive integer."
        raise ValueError(msg)
    return expires_in


class ObjectStorage(ABC):
    """Provider-agnostic async object storage abstraction (local filesystem <-> S3)."""

    @abstractmethod
    async def put_stream(
        self,
        key: str,
        data: StreamData,
        *,
        content_type: str,
        content_disposition: str | None = None,
    ) -> ObjectMetadata:
        """Stream bytes into storage atomically, setting safe content metadata at PUT time."""

    @abstractmethod
    def get_stream(
        self,
        key: str,
        *,
        chunk_size: int = DEFAULT_STREAM_CHUNK_SIZE,
    ) -> AsyncIterator[bytes]:
        """Yield stored object bytes in bounded chunks; raise FileNotFoundError if missing."""

    @abstractmethod
    async def get_bytes(self, key: str) -> bytes:
        """Read full object bytes into memory; raise FileNotFoundError if missing."""

    @abstractmethod
    async def head(self, key: str) -> ObjectMetadata | None:
        """Return object metadata or None if absent."""

    @abstractmethod
    async def delete(self, key: str) -> None:
        """Delete a single object idempotently."""

    @abstractmethod
    async def delete_prefix(self, prefix: str) -> int:
        """Delete all objects strictly under a trailing-slash prefix; return count deleted."""

    @abstractmethod
    async def presign_put(
        self,
        key: str,
        *,
        content_type: str,
        content_disposition: str | None = None,
        expires_in: int,
    ) -> PresignedUpload:
        """Mint a short-lived direct upload URL with signed Content-Type/Disposition headers."""

    @abstractmethod
    async def presign_get(
        self,
        key: str,
        *,
        expires_in: int,
        content_type: str | None = None,
    ) -> PresignedDownload:
        """Mint a short-lived download URL without relying on response-* query overrides."""


def create_object_storage(settings: Settings) -> ObjectStorage:
    """Instantiate the configured ObjectStorage backend strictly from validated Settings."""
    from provena.storage.local import LocalObjectStorage  # noqa: PLC0415
    from provena.storage.s3 import S3ObjectStorage  # noqa: PLC0415

    if settings.STORAGE_BACKEND == "local":
        if not settings.LOCAL_STORAGE_PATH:
            msg = "LOCAL_STORAGE_PATH is required when STORAGE_BACKEND='local'."
            raise ValueError(msg)
        return LocalObjectStorage(settings.LOCAL_STORAGE_PATH)

    if (
        settings.S3_ENDPOINT_URL is None
        or settings.S3_BUCKET is None
        or settings.S3_REGION is None
        or settings.S3_ACCESS_KEY_ID is None
        or settings.S3_SECRET_ACCESS_KEY is None
    ):
        msg = "Incomplete S3 configuration for STORAGE_BACKEND='s3'."
        raise ValueError(msg)

    return S3ObjectStorage(
        endpoint_url=settings.S3_ENDPOINT_URL,
        bucket=settings.S3_BUCKET,
        region=settings.S3_REGION,
        access_key_id=settings.S3_ACCESS_KEY_ID.get_secret_value(),
        secret_access_key=settings.S3_SECRET_ACCESS_KEY.get_secret_value(),
        addressing_style=settings.S3_ADDRESSING_STYLE,
    )
