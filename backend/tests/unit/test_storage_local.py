from __future__ import annotations

import asyncio
from io import BytesIO
from typing import TYPE_CHECKING

import pytest

from provena.storage.base import (
    ObjectStorage,
    validate_storage_key,
    validate_storage_prefix,
)
from provena.storage.local import LocalObjectStorage

if TYPE_CHECKING:
    from collections.abc import AsyncIterator
    from pathlib import Path


async def _async_chunks(parts: list[bytes]) -> AsyncIterator[bytes]:
    for part in parts:
        yield part


async def _failing_chunks(first: bytes) -> AsyncIterator[bytes]:
    yield first
    msg = "simulated stream failure"
    raise RuntimeError(msg)


@pytest.mark.unit
def test_local_storage_implements_abc(tmp_path: Path) -> None:
    storage = LocalObjectStorage(tmp_path)
    assert isinstance(storage, ObjectStorage)


@pytest.mark.unit
@pytest.mark.parametrize(
    "bad_key",
    [
        "",
        "   ",
        "../secret.txt",
        "workspaces/../../etc/passwd",
        "/etc/passwd",
        "workspaces\\id\\file.pdf",
        "C:file.pdf",
        "C:/file.pdf",
        "workspaces/id/\x00evil.pdf",
        "workspaces/./file.pdf",
        "workspaces//file.pdf",
        "workspaces/id/file\nname.pdf",
    ],
)
def test_validate_storage_key_rejects_traversal_and_unsafe_paths(bad_key: str) -> None:
    with pytest.raises(ValueError, match="Invalid storage key"):
        validate_storage_key(bad_key)


@pytest.mark.unit
@pytest.mark.parametrize(
    "bad_prefix",
    [
        "",
        "/",
        "workspaces/123",
        "../",
        "workspaces/../",
        "workspaces\\123\\",
        "workspaces/123/\x00/",
    ],
)
def test_validate_storage_prefix_requires_safe_trailing_slash(bad_prefix: str) -> None:
    with pytest.raises(ValueError, match="Invalid storage prefix"):
        validate_storage_prefix(bad_prefix)


@pytest.mark.unit
async def test_local_storage_put_get_stream_head_delete_roundtrip(tmp_path: Path) -> None:
    storage = LocalObjectStorage(tmp_path)
    key = "workspaces/ws-1/docs/sample.pdf"

    assert await storage.head(key) is None

    meta = await storage.put_stream(
        key,
        _async_chunks([b"%PDF-", b"1.7 ", b"hello"]),
        content_type="application/pdf",
        content_disposition='inline; filename="sample.pdf"',
    )
    assert meta.key == key
    assert meta.size_bytes == len(b"%PDF-1.7 hello")
    assert meta.content_type == "application/pdf"

    head_meta = await storage.head(key)
    assert head_meta is not None
    assert head_meta.size_bytes == len(b"%PDF-1.7 hello")
    assert head_meta.content_type == "application/pdf"

    assert await storage.get_bytes(key) == b"%PDF-1.7 hello"

    streamed = bytearray()
    async for chunk in storage.get_stream(key, chunk_size=4):
        streamed.extend(chunk)
    assert bytes(streamed) == b"%PDF-1.7 hello"

    existing_path = await storage.resolve_existing_path(key)
    assert await asyncio.to_thread(existing_path.is_file)
    resolved_existing = await asyncio.to_thread(existing_path.resolve)
    resolved_root = await asyncio.to_thread(tmp_path.resolve)
    assert resolved_existing.is_relative_to(resolved_root)

    await storage.delete(key)
    assert await storage.head(key) is None
    # Idempotent repeat delete
    await storage.delete(key)

    with pytest.raises(FileNotFoundError):
        await storage.get_bytes(key)
    with pytest.raises(FileNotFoundError):
        async for _ in storage.get_stream(key):
            pass


@pytest.mark.unit
async def test_local_storage_put_stream_supports_binary_io(tmp_path: Path) -> None:
    storage = LocalObjectStorage(tmp_path)
    key = "workspaces/ws-1/note.txt"
    meta = await storage.put_stream(key, BytesIO(b"hello world"), content_type="text/plain")
    assert meta.size_bytes == 11
    assert await storage.get_bytes(key) == b"hello world"


@pytest.mark.unit
async def test_local_storage_atomic_write_preserves_previous_file_on_failure(
    tmp_path: Path,
) -> None:
    storage = LocalObjectStorage(tmp_path)
    key = "workspaces/ws-1/doc.bin"
    await storage.put_stream(
        key, BytesIO(b"original-good-data"), content_type="application/octet-stream"
    )

    with pytest.raises(RuntimeError, match="simulated stream failure"):
        await storage.put_stream(
            key,
            _failing_chunks(b"partial-corrupt"),
            content_type="application/octet-stream",
        )

    assert await storage.get_bytes(key) == b"original-good-data"
    leftover_tmps = await asyncio.to_thread(lambda: list(tmp_path.rglob(".tmp-*")))
    assert leftover_tmps == []


@pytest.mark.unit
async def test_local_storage_blocks_traversal_and_symlink_escape(tmp_path: Path) -> None:
    root = tmp_path / "storage"
    outside = tmp_path / "outside.txt"
    outside.write_text("top-secret", encoding="utf-8")
    root.mkdir()
    storage = LocalObjectStorage(root)

    with pytest.raises(ValueError, match="Invalid storage key"):
        await storage.put_stream("../escape.txt", BytesIO(b"x"), content_type="text/plain")
    with pytest.raises(ValueError, match="Invalid storage key"):
        await storage.get_bytes("../outside.txt")
    with pytest.raises(ValueError, match="Invalid storage key"):
        await storage.delete("../outside.txt")
    with pytest.raises(ValueError, match="Invalid storage prefix"):
        await storage.delete_prefix("../")

    link_path = root / "link.txt"
    try:
        link_path.symlink_to(outside)
    except OSError:
        pytest.skip("OS does not permit unprivileged symlinks in this environment")

    with pytest.raises(ValueError, match="traversal"):
        await storage.get_bytes("link.txt")
    with pytest.raises(ValueError, match="traversal"):
        await storage.put_stream("link.txt", BytesIO(b"overwrite"), content_type="text/plain")
    assert outside.read_text(encoding="utf-8") == "top-secret"


@pytest.mark.unit
async def test_local_storage_delete_prefix_isolates_siblings_and_keeps_root(
    tmp_path: Path,
) -> None:
    storage = LocalObjectStorage(tmp_path)
    await storage.put_stream("workspaces/12/a.pdf", BytesIO(b"a"), content_type="application/pdf")
    await storage.put_stream("workspaces/12/nested/b.png", BytesIO(b"b"), content_type="image/png")
    await storage.put_stream(
        "workspaces/123/keep.pdf", BytesIO(b"k"), content_type="application/pdf"
    )

    deleted = await storage.delete_prefix("workspaces/12/")
    assert deleted == 2
    assert await storage.head("workspaces/12/a.pdf") is None
    assert await storage.head("workspaces/12/nested/b.png") is None
    assert await storage.get_bytes("workspaces/123/keep.pdf") == b"k"
    assert await asyncio.to_thread(tmp_path.exists)

    # Non-existent prefix returns 0 cleanly
    assert await storage.delete_prefix("workspaces/missing/") == 0


@pytest.mark.unit
async def test_local_storage_presign_methods_fail_closed(tmp_path: Path) -> None:
    storage = LocalObjectStorage(tmp_path)
    with pytest.raises(NotImplementedError):
        await storage.presign_put(
            "workspaces/1/a.pdf", content_type="application/pdf", expires_in=900
        )
    with pytest.raises(NotImplementedError):
        await storage.presign_get("workspaces/1/a.pdf", expires_in=900)
