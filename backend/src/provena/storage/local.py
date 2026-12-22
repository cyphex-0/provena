from __future__ import annotations

import asyncio
import contextlib
import mimetypes
import os
import tempfile
from collections.abc import AsyncIterator
from pathlib import Path
from typing import BinaryIO

from provena.storage.base import (
    DEFAULT_STREAM_CHUNK_SIZE,
    ObjectMetadata,
    ObjectStorage,
    PresignedDownload,
    PresignedUpload,
    StreamData,
    validate_storage_key,
    validate_storage_prefix,
)


def _open_temp_file(target: Path) -> tuple[Path, BinaryIO]:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, raw_path = tempfile.mkstemp(prefix=".tmp-", dir=target.parent)
    return Path(raw_path), os.fdopen(fd, "wb")


def _write_binary_source(
    handle: BinaryIO,
    source: BinaryIO,
    chunk_size: int = DEFAULT_STREAM_CHUNK_SIZE,
) -> int:
    total = 0
    while True:
        chunk = source.read(chunk_size)
        if not chunk:
            break
        handle.write(chunk)
        total += len(chunk)
    return total


def _finalize_atomic_write(handle: BinaryIO, tmp_path: Path, target: Path) -> None:
    handle.flush()
    os.fsync(handle.fileno())
    handle.close()
    tmp_path.replace(target)


def _abort_temp_write(handle: BinaryIO | None, tmp_path: Path | None) -> None:
    if handle is not None and not handle.closed:
        handle.close()
    if tmp_path is not None:
        tmp_path.unlink(missing_ok=True)


def _read_next_chunk(handle: BinaryIO, chunk_size: int) -> bytes:
    return handle.read(chunk_size)


def _stat_file(target: Path, key: str) -> ObjectMetadata | None:
    if not target.exists() or not target.is_file():
        return None
    guessed_type, _ = mimetypes.guess_type(target.name)
    return ObjectMetadata(
        key=key,
        size_bytes=target.stat().st_size,
        content_type=guessed_type,
        content_disposition=None,
        etag=None,
    )


def _unlink_files_in_dir(root: Path, current: Path, filenames: list[str]) -> int:
    deleted = 0
    for filename in filenames:
        entry = current / filename
        if entry.is_symlink():
            entry.unlink(missing_ok=True)
            deleted += 1
            continue
        if not entry.resolve().is_relative_to(root):
            msg = "Invalid storage key: path traversal blocked."
            raise ValueError(msg)
        entry.unlink(missing_ok=True)
        deleted += 1
    return deleted


def _remove_subdirs(current: Path, dirnames: list[str]) -> None:
    for dirname in dirnames:
        sub = current / dirname
        if sub.is_symlink():
            sub.unlink(missing_ok=True)
            continue
        with contextlib.suppress(OSError):
            sub.rmdir()


def _delete_prefix_sync(root: Path, target_dir: Path) -> int:
    if not target_dir.exists() and not target_dir.is_symlink():
        return 0
    if target_dir.is_symlink():
        msg = "Invalid storage prefix: symlink traversal blocked."
        raise ValueError(msg)

    deleted = 0
    for dirpath, dirnames, filenames in os.walk(target_dir, topdown=False, followlinks=False):
        current = Path(dirpath)
        deleted += _unlink_files_in_dir(root, current, filenames)
        _remove_subdirs(current, dirnames)
    if target_dir != root:
        with contextlib.suppress(OSError):
            target_dir.rmdir()
    return deleted


class LocalObjectStorage(ObjectStorage):
    """Traversal-safe, atomic local filesystem ObjectStorage adapter."""

    def __init__(self, root_path: str | Path) -> None:
        self._root = Path(root_path).resolve()

    @property
    def root(self) -> Path:
        return self._root

    def _resolve_safe_path(self, key: str) -> Path:
        clean_key = validate_storage_key(key)
        candidate = (self._root / clean_key).resolve()
        if candidate == self._root or not candidate.is_relative_to(self._root):
            msg = "Invalid storage key: path traversal blocked."
            raise ValueError(msg)
        return candidate

    def _resolve_safe_prefix_dir(self, prefix: str) -> Path:
        clean_prefix = validate_storage_prefix(prefix)
        raw_dir = self._root / clean_prefix.rstrip("/")
        if raw_dir.is_symlink():
            msg = "Invalid storage prefix: symlink path traversal blocked."
            raise ValueError(msg)
        candidate = raw_dir.resolve()
        if candidate == self._root or not candidate.is_relative_to(self._root):
            msg = "Invalid storage prefix: path traversal blocked."
            raise ValueError(msg)
        return candidate

    async def resolve_existing_path(self, key: str) -> Path:
        """Resolve and validate an existing file path for Starlette Range streaming (P17)."""
        target = self._resolve_safe_path(key)
        exists = await asyncio.to_thread(target.is_file)
        if not exists:
            msg = f"Storage object not found: {key}"
            raise FileNotFoundError(msg)
        return target

    async def put_stream(
        self,
        key: str,
        data: StreamData,
        *,
        content_type: str,
        content_disposition: str | None = None,
    ) -> ObjectMetadata:
        clean_key = validate_storage_key(key)
        target = self._resolve_safe_path(clean_key)
        tmp_path: Path | None = None
        handle: BinaryIO | None = None
        total = 0

        try:
            tmp_path, handle = await asyncio.to_thread(_open_temp_file, target)
            if isinstance(data, AsyncIterator):
                async for chunk in data:
                    if not chunk:
                        continue
                    await asyncio.to_thread(handle.write, chunk)
                    total += len(chunk)
            else:
                total = await asyncio.to_thread(_write_binary_source, handle, data)
            await asyncio.to_thread(_finalize_atomic_write, handle, tmp_path, target)
        except BaseException:
            await asyncio.to_thread(_abort_temp_write, handle, tmp_path)
            raise

        return ObjectMetadata(
            key=clean_key,
            size_bytes=total,
            content_type=content_type,
            content_disposition=content_disposition,
            etag=None,
        )

    async def get_stream(
        self,
        key: str,
        *,
        chunk_size: int = DEFAULT_STREAM_CHUNK_SIZE,
    ) -> AsyncIterator[bytes]:
        if chunk_size <= 0:
            msg = "chunk_size must be a positive integer."
            raise ValueError(msg)
        target = await self.resolve_existing_path(key)
        handle: BinaryIO = await asyncio.to_thread(target.open, "rb")
        try:
            while True:
                chunk = await asyncio.to_thread(_read_next_chunk, handle, chunk_size)
                if not chunk:
                    break
                yield chunk
        finally:
            await asyncio.to_thread(handle.close)

    async def get_bytes(self, key: str) -> bytes:
        target = await self.resolve_existing_path(key)
        return await asyncio.to_thread(target.read_bytes)

    async def head(self, key: str) -> ObjectMetadata | None:
        clean_key = validate_storage_key(key)
        target = self._resolve_safe_path(clean_key)
        return await asyncio.to_thread(_stat_file, target, clean_key)

    async def delete(self, key: str) -> None:
        target = self._resolve_safe_path(key)
        await asyncio.to_thread(target.unlink, missing_ok=True)

    async def delete_prefix(self, prefix: str) -> int:
        target_dir = self._resolve_safe_prefix_dir(prefix)
        return await asyncio.to_thread(_delete_prefix_sync, self._root, target_dir)

    async def presign_put(
        self,
        key: str,
        *,
        content_type: str,
        content_disposition: str | None = None,
        expires_in: int,
    ) -> PresignedUpload:
        _ = (key, content_type, content_disposition, expires_in)
        msg = "Presigned PUT is not supported in local storage mode; use direct_backend uploads."
        raise NotImplementedError(msg)

    async def presign_get(
        self,
        key: str,
        *,
        expires_in: int,
        content_type: str | None = None,
    ) -> PresignedDownload:
        _ = (key, expires_in, content_type)
        msg = (
            "Presigned GET is not supported in local storage mode; "
            "use resource-bound HMAC URLs via core.security.build_signed_resource_url."
        )
        raise NotImplementedError(msg)
