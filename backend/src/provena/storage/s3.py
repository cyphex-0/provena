from __future__ import annotations

import asyncio
import tempfile
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any, BinaryIO, Literal

import boto3  # type: ignore[import-untyped]
import structlog
from botocore.config import Config  # type: ignore[import-untyped]
from botocore.exceptions import ClientError  # type: ignore[import-untyped]

from provena.storage.base import (
    DEFAULT_STREAM_CHUNK_SIZE,
    ObjectMetadata,
    ObjectStorage,
    PresignedDownload,
    PresignedUpload,
    StreamData,
    validate_presign_ttl,
    validate_storage_key,
    validate_storage_prefix,
)

logger = structlog.get_logger("provena.storage.s3")
S3AddressingStyle = Literal["path", "virtual"]
_SPOOL_MAX_MEMORY_BYTES = 1024 * 1024  # Roll >1 MiB uploads to disk (512 MB container safety).
_S3_DELETE_BATCH_SIZE = 1000
_NOT_FOUND_CODES: frozenset[str] = frozenset({"404", "NoSuchKey", "NotFound"})
_BATCH_DELETE_UNSUPPORTED_CODES: frozenset[str] = frozenset(
    {"InvalidRequest", "MalformedXML", "NotImplemented"}
)


def _client_error_code(exc: ClientError) -> str:
    error_info = exc.response.get("Error", {}) if isinstance(exc.response, dict) else {}
    return str(error_info.get("Code", ""))


def _is_not_found_error(exc: ClientError) -> bool:
    code = _client_error_code(exc)
    meta = exc.response.get("ResponseMetadata", {}) if isinstance(exc.response, dict) else {}
    http_status = meta.get("HTTPStatusCode")
    return code in _NOT_FOUND_CODES or http_status == 404  # noqa: PLR2004


def _is_batch_delete_unsupported(exc: ClientError) -> bool:
    code = _client_error_code(exc)
    if code in _BATCH_DELETE_UNSUPPORTED_CODES:
        return True
    error_info = exc.response.get("Error", {}) if isinstance(exc.response, dict) else {}
    message = str(error_info.get("Message", "")).lower()
    return "required property 'body'" in message


def _copy_binary_to_spool(spool: tempfile.SpooledTemporaryFile[bytes], source: BinaryIO) -> int:
    total = 0
    while True:
        chunk = source.read(DEFAULT_STREAM_CHUNK_SIZE)
        if not chunk:
            break
        spool.write(chunk)
        total += len(chunk)
    return total


@dataclass(frozen=True)
class _SpoolPutRequest:
    bucket: str
    key: str
    size_bytes: int
    content_type: str
    content_disposition: str | None


def _upload_spool(
    client: Any,
    spool: tempfile.SpooledTemporaryFile[bytes],
    req: _SpoolPutRequest,
) -> dict[str, Any]:
    spool.seek(0)
    params: dict[str, Any] = {
        "Bucket": req.bucket,
        "Key": req.key,
        "Body": spool,
        "ContentLength": req.size_bytes,
        "ContentType": req.content_type,
    }
    if req.content_disposition is not None:
        params["ContentDisposition"] = req.content_disposition
    result: dict[str, Any] = client.put_object(**params)
    return result


def _delete_batch_sync(  # noqa: PLR0913 — explicit batch-delete state transition helper
    client: Any,
    *,
    bucket: str,
    prefix: str,
    batch: list[dict[str, str]],
    use_single_delete: bool,
    warned_fallback: bool,
) -> tuple[int, bool, bool]:
    if not use_single_delete:
        try:
            resp: dict[str, Any] = client.delete_objects(
                Bucket=bucket,
                Delete={"Objects": batch, "Quiet": False},
            )
        except ClientError as exc:
            if not _is_batch_delete_unsupported(exc):
                raise
            use_single_delete = True
            if not warned_fallback:
                logger.warning(
                    "s3_delete_objects_fallback_single",
                    bucket=bucket,
                    prefix=prefix,
                    error_code=_client_error_code(exc),
                )
                warned_fallback = True
        else:
            errors = resp.get("Errors") or []
            if errors:
                msg = f"S3 delete_prefix failed for prefix {prefix!r}: {len(errors)} object errors."
                raise RuntimeError(msg)
            return len(batch), use_single_delete, warned_fallback

    for entry in batch:
        client.delete_object(Bucket=bucket, Key=entry["Key"])
    return len(batch), use_single_delete, warned_fallback


def _delete_prefix_sync(client: Any, *, bucket: str, prefix: str) -> int:
    deleted_total = 0
    continuation_token: str | None = None
    use_single_delete = False
    warned_fallback = False

    while True:
        list_kwargs: dict[str, Any] = {"Bucket": bucket, "Prefix": prefix}
        if continuation_token is not None:
            list_kwargs["ContinuationToken"] = continuation_token
        page: dict[str, Any] = client.list_objects_v2(**list_kwargs)
        contents = page.get("Contents") or []
        keys = [{"Key": str(item["Key"])} for item in contents if "Key" in item]

        for offset in range(0, len(keys), _S3_DELETE_BATCH_SIZE):
            batch = keys[offset : offset + _S3_DELETE_BATCH_SIZE]
            deleted, use_single_delete, warned_fallback = _delete_batch_sync(
                client,
                bucket=bucket,
                prefix=prefix,
                batch=batch,
                use_single_delete=use_single_delete,
                warned_fallback=warned_fallback,
            )
            deleted_total += deleted

        if not page.get("IsTruncated"):
            break
        continuation_token = page.get("NextContinuationToken")
        if not continuation_token:
            break

    return deleted_total


class S3ObjectStorage(ObjectStorage):
    """boto3 S3-compatible ObjectStorage adapter (Neon Object Storage, R2, AWS S3, MinIO)."""

    def __init__(  # noqa: PLR0913 — explicit env-mapped S3 configuration contract
        self,
        *,
        endpoint_url: str,
        bucket: str,
        region: str,
        access_key_id: str,
        secret_access_key: str,
        addressing_style: S3AddressingStyle = "path",
        client: Any | None = None,
    ) -> None:
        self._bucket = bucket
        self._addressing_style = addressing_style
        if client is not None:
            self._client = client
        else:
            config = Config(
                s3={"addressing_style": addressing_style},
                signature_version="s3v4",
            )
            self._client = boto3.client(
                "s3",
                endpoint_url=endpoint_url,
                region_name=region,
                aws_access_key_id=access_key_id,
                aws_secret_access_key=secret_access_key,
                config=config,
            )

    @property
    def bucket(self) -> str:
        return self._bucket

    @property
    def addressing_style(self) -> S3AddressingStyle:
        return self._addressing_style

    async def put_stream(
        self,
        key: str,
        data: StreamData,
        *,
        content_type: str,
        content_disposition: str | None = None,
    ) -> ObjectMetadata:
        clean_key = validate_storage_key(key)
        size_bytes = 0
        with tempfile.SpooledTemporaryFile(
            max_size=_SPOOL_MAX_MEMORY_BYTES,
            mode="w+b",
        ) as spool:
            if isinstance(data, AsyncIterator):
                async for chunk in data:
                    if not chunk:
                        continue
                    await asyncio.to_thread(spool.write, chunk)
                    size_bytes += len(chunk)
            else:
                size_bytes = await asyncio.to_thread(_copy_binary_to_spool, spool, data)

            req = _SpoolPutRequest(
                bucket=self._bucket,
                key=clean_key,
                size_bytes=size_bytes,
                content_type=content_type,
                content_disposition=content_disposition,
            )
            resp = await asyncio.to_thread(_upload_spool, self._client, spool, req)

        etag = resp.get("ETag")
        return ObjectMetadata(
            key=clean_key,
            size_bytes=size_bytes,
            content_type=content_type,
            content_disposition=content_disposition,
            etag=str(etag) if etag is not None else None,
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
        clean_key = validate_storage_key(key)
        try:
            resp: dict[str, Any] = await asyncio.to_thread(
                self._client.get_object,
                Bucket=self._bucket,
                Key=clean_key,
            )
        except ClientError as exc:
            if _is_not_found_error(exc):
                msg = f"Storage object not found: {clean_key}"
                raise FileNotFoundError(msg) from exc
            raise

        body = resp["Body"]
        try:
            while True:
                chunk: bytes = await asyncio.to_thread(body.read, chunk_size)
                if not chunk:
                    break
                yield chunk
        finally:
            await asyncio.to_thread(body.close)

    async def get_bytes(self, key: str) -> bytes:
        chunks = bytearray()
        async for chunk in self.get_stream(key):
            chunks.extend(chunk)
        return bytes(chunks)

    async def head(self, key: str) -> ObjectMetadata | None:
        clean_key = validate_storage_key(key)
        try:
            resp: dict[str, Any] = await asyncio.to_thread(
                self._client.head_object,
                Bucket=self._bucket,
                Key=clean_key,
            )
        except ClientError as exc:
            if _is_not_found_error(exc):
                return None
            raise

        etag = resp.get("ETag")
        return ObjectMetadata(
            key=clean_key,
            size_bytes=int(resp.get("ContentLength", 0)),
            content_type=resp.get("ContentType"),
            content_disposition=resp.get("ContentDisposition"),
            etag=str(etag) if etag is not None else None,
        )

    async def delete(self, key: str) -> None:
        clean_key = validate_storage_key(key)
        await asyncio.to_thread(
            self._client.delete_object,
            Bucket=self._bucket,
            Key=clean_key,
        )

    async def delete_prefix(self, prefix: str) -> int:
        clean_prefix = validate_storage_prefix(prefix)
        return await asyncio.to_thread(
            _delete_prefix_sync,
            self._client,
            bucket=self._bucket,
            prefix=clean_prefix,
        )

    async def presign_put(
        self,
        key: str,
        *,
        content_type: str,
        content_disposition: str | None = None,
        expires_in: int,
    ) -> PresignedUpload:
        clean_key = validate_storage_key(key)
        ttl = validate_presign_ttl(expires_in)
        params: dict[str, Any] = {
            "Bucket": self._bucket,
            "Key": clean_key,
            "ContentType": content_type,
        }
        headers: dict[str, str] = {"Content-Type": content_type}
        if content_disposition is not None:
            params["ContentDisposition"] = content_disposition
            headers["Content-Disposition"] = content_disposition

        url: str = await asyncio.to_thread(
            self._client.generate_presigned_url,
            "put_object",
            Params=params,
            ExpiresIn=ttl,
        )
        return PresignedUpload(
            url=url,
            storage_key=clean_key,
            expires_in=ttl,
            headers=headers,
        )

    async def presign_get(
        self,
        key: str,
        *,
        expires_in: int,
        content_type: str | None = None,
    ) -> PresignedDownload:
        clean_key = validate_storage_key(key)
        ttl = validate_presign_ttl(expires_in)
        # Never rely on response-* query overrides on presigned GETs; set safe headers at PUT time.
        url: str = await asyncio.to_thread(
            self._client.generate_presigned_url,
            "get_object",
            Params={"Bucket": self._bucket, "Key": clean_key},
            ExpiresIn=ttl,
        )
        return PresignedDownload(url=url, expires_in=ttl, content_type=content_type)
