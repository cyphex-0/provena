from __future__ import annotations

from io import BytesIO
from typing import TYPE_CHECKING, Any
from unittest.mock import patch

import pytest
from botocore.exceptions import ClientError

from provena.storage.base import ObjectStorage
from provena.storage.s3 import S3ObjectStorage

if TYPE_CHECKING:
    from collections.abc import AsyncIterator


async def _async_chunks(parts: list[bytes]) -> AsyncIterator[bytes]:
    for part in parts:
        yield part


class _FakeBody:
    def __init__(self, data: bytes) -> None:
        self._buf = BytesIO(data)
        self.closed = False

    def read(self, amt: int = -1) -> bytes:
        return self._buf.read(amt)

    def close(self) -> None:
        self.closed = True


class _FakeS3Client:
    def __init__(self) -> None:
        self.put_calls: list[dict[str, Any]] = []
        self.head_calls: list[dict[str, Any]] = []
        self.get_calls: list[dict[str, Any]] = []
        self.delete_calls: list[dict[str, Any]] = []
        self.delete_batch_calls: list[dict[str, Any]] = []
        self.presign_calls: list[tuple[str, dict[str, Any], int]] = []
        self.objects: dict[str, dict[str, Any]] = {}
        self.last_body: _FakeBody | None = None
        self.delete_batch_errors: list[dict[str, Any]] = []

    def put_object(self, **kwargs: Any) -> dict[str, Any]:
        body = kwargs["Body"].read()
        self.put_calls.append({**kwargs, "BodyBytes": body})
        self.objects[kwargs["Key"]] = {
            "body": body,
            "ContentType": kwargs.get("ContentType"),
            "ContentDisposition": kwargs.get("ContentDisposition"),
            "ETag": '"etag-123"',
        }
        return {"ETag": '"etag-123"'}

    def head_object(self, **kwargs: Any) -> dict[str, Any]:
        self.head_calls.append(kwargs)
        item = self.objects.get(kwargs["Key"])
        if item is None:
            raise ClientError({"Error": {"Code": "404", "Message": "Not Found"}}, "HeadObject")
        return {
            "ContentLength": len(item["body"]),
            "ContentType": item["ContentType"],
            "ContentDisposition": item["ContentDisposition"],
            "ETag": item["ETag"],
        }

    def get_object(self, **kwargs: Any) -> dict[str, Any]:
        self.get_calls.append(kwargs)
        item = self.objects.get(kwargs["Key"])
        if item is None:
            raise ClientError({"Error": {"Code": "NoSuchKey", "Message": "Missing"}}, "GetObject")
        body = _FakeBody(item["body"])
        self.last_body = body
        return {
            "Body": body,
            "ContentLength": len(item["body"]),
            "ContentType": item["ContentType"],
        }

    def delete_object(self, **kwargs: Any) -> dict[str, Any]:
        self.delete_calls.append(kwargs)
        self.objects.pop(kwargs["Key"], None)
        return {}

    def list_objects_v2(self, **kwargs: Any) -> dict[str, Any]:
        prefix = kwargs["Prefix"]
        token = kwargs.get("ContinuationToken")
        matching = sorted(k for k in self.objects if k.startswith(prefix))
        if token is not None:
            matching = [k for k in matching if k > token]
        page = matching[:2]
        out: dict[str, Any] = {"Contents": [{"Key": k} for k in page], "IsTruncated": False}
        if len(matching) > 2:
            out["IsTruncated"] = True
            out["NextContinuationToken"] = page[-1]
        return out

    def delete_objects(self, **kwargs: Any) -> dict[str, Any]:
        self.delete_batch_calls.append(kwargs)
        if self.delete_batch_errors:
            return {"Deleted": [], "Errors": self.delete_batch_errors}
        deleted = []
        for entry in kwargs["Delete"]["Objects"]:
            self.objects.pop(entry["Key"], None)
            deleted.append({"Key": entry["Key"]})
        return {"Deleted": deleted, "Errors": []}

    def generate_presigned_url(
        self,
        operation: str,
        *,
        Params: dict[str, Any],  # noqa: N803 — mirrors boto3 API kwarg
        ExpiresIn: int,  # noqa: N803 — mirrors boto3 API kwarg
    ) -> str:
        self.presign_calls.append((operation, Params, ExpiresIn))
        return f"https://storage.example.neon.tech/{Params['Bucket']}/{Params['Key']}?sig=fake"


@pytest.mark.unit
def test_s3_storage_configures_path_style_and_s3v4() -> None:
    captured: dict[str, Any] = {}

    def _fake_boto_client(service: str, **kwargs: Any) -> _FakeS3Client:
        captured["service"] = service
        captured["kwargs"] = kwargs
        return _FakeS3Client()

    with patch("provena.storage.s3.boto3.client", side_effect=_fake_boto_client):
        storage = S3ObjectStorage(
            endpoint_url="https://storage.example.neon.tech",
            bucket="provena-bucket",
            region="ap-southeast-1",
            access_key_id="ak-test",
            secret_access_key="sk-test",  # noqa: S106
            addressing_style="path",
        )

    assert isinstance(storage, ObjectStorage)
    assert captured["service"] == "s3"
    cfg = captured["kwargs"]["config"]
    assert cfg.s3 == {"addressing_style": "path"}
    assert cfg.signature_version == "s3v4"
    assert captured["kwargs"]["endpoint_url"] == "https://storage.example.neon.tech"
    assert captured["kwargs"]["region_name"] == "ap-southeast-1"


@pytest.mark.unit
async def test_s3_storage_put_sets_headers_and_roundtrips() -> None:
    fake = _FakeS3Client()
    storage = S3ObjectStorage(
        endpoint_url="https://storage.example.neon.tech",
        bucket="provena-bucket",
        region="ap-southeast-1",
        access_key_id="ak-test",
        secret_access_key="sk-test",  # noqa: S106
        client=fake,
    )
    key = "workspaces/ws-1/policy.pdf"

    assert await storage.head(key) is None

    meta = await storage.put_stream(
        key,
        _async_chunks([b"%PDF-", b"1.7"]),
        content_type="application/pdf",
        content_disposition='inline; filename="policy.pdf"',
    )
    assert meta.size_bytes == 8
    assert meta.etag == '"etag-123"'
    assert fake.put_calls[0]["ContentType"] == "application/pdf"
    assert fake.put_calls[0]["ContentDisposition"] == 'inline; filename="policy.pdf"'
    assert fake.put_calls[0]["ContentLength"] == 8

    head = await storage.head(key)
    assert head is not None
    assert head.content_type == "application/pdf"
    assert head.content_disposition == 'inline; filename="policy.pdf"'

    assert await storage.get_bytes(key) == b"%PDF-1.7"
    assert fake.last_body is not None
    assert fake.last_body.closed

    streamed = bytearray()
    async for chunk in storage.get_stream(key, chunk_size=3):
        streamed.extend(chunk)
    assert bytes(streamed) == b"%PDF-1.7"
    assert fake.last_body.closed

    await storage.delete(key)
    assert await storage.head(key) is None
    with pytest.raises(FileNotFoundError):
        await storage.get_bytes(key)


@pytest.mark.unit
async def test_s3_storage_presign_put_and_get_contract() -> None:
    fake = _FakeS3Client()
    storage = S3ObjectStorage(
        endpoint_url="https://storage.example.neon.tech",
        bucket="provena-bucket",
        region="ap-southeast-1",
        access_key_id="ak-test",
        secret_access_key="sk-test",  # noqa: S106
        client=fake,
    )

    upload = await storage.presign_put(
        "workspaces/ws-1/file.csv",
        content_type="text/csv; charset=utf-8",
        content_disposition='attachment; filename="file.csv"',
        expires_in=600,
    )
    assert upload.headers == {
        "Content-Type": "text/csv; charset=utf-8",
        "Content-Disposition": 'attachment; filename="file.csv"',
    }
    op_put, params_put, exp_put = fake.presign_calls[0]
    assert op_put == "put_object"
    assert params_put["ContentType"] == "text/csv; charset=utf-8"
    assert params_put["ContentDisposition"] == 'attachment; filename="file.csv"'
    assert exp_put == 600

    download = await storage.presign_get(
        "workspaces/ws-1/file.csv",
        expires_in=900,
        content_type="text/csv; charset=utf-8",
    )
    assert download.expires_in == 900
    assert download.content_type == "text/csv; charset=utf-8"
    op_get, params_get, exp_get = fake.presign_calls[1]
    assert op_get == "get_object"
    # Never rely on response-* query overrides on presigned GETs.
    assert "ResponseContentType" not in params_get
    assert "ResponseContentDisposition" not in params_get
    assert exp_get == 900

    with pytest.raises(ValueError, match="expires_in"):
        await storage.presign_get("workspaces/ws-1/file.csv", expires_in=0)
    with pytest.raises(ValueError, match="expires_in"):
        await storage.presign_put(
            "workspaces/ws-1/file.csv", content_type="text/csv", expires_in=-1
        )


@pytest.mark.unit
async def test_s3_storage_delete_prefix_paginates_and_fails_loudly_on_errors() -> None:
    fake = _FakeS3Client()
    storage = S3ObjectStorage(
        endpoint_url="https://storage.example.neon.tech",
        bucket="provena-bucket",
        region="ap-southeast-1",
        access_key_id="ak-test",
        secret_access_key="sk-test",  # noqa: S106
        client=fake,
    )
    for name in ("a.pdf", "b.pdf", "c.pdf"):
        await storage.put_stream(
            f"workspaces/ws-1/{name}", BytesIO(b"x"), content_type="application/pdf"
        )
    await storage.put_stream(
        "workspaces/ws-10/keep.pdf", BytesIO(b"k"), content_type="application/pdf"
    )

    count = await storage.delete_prefix("workspaces/ws-1/")
    assert count == 3
    assert len(fake.delete_batch_calls) == 2
    assert "workspaces/ws-10/keep.pdf" in fake.objects

    await storage.put_stream(
        "workspaces/ws-2/fail.pdf", BytesIO(b"x"), content_type="application/pdf"
    )
    fake.delete_batch_errors = [{"Key": "workspaces/ws-2/fail.pdf", "Code": "AccessDenied"}]
    with pytest.raises(RuntimeError, match="delete_prefix failed"):
        await storage.delete_prefix("workspaces/ws-2/")


@pytest.mark.unit
async def test_s3_storage_delete_prefix_falls_back_to_single_delete_on_supabase_error() -> None:
    class _SupabaseFakeS3Client(_FakeS3Client):
        def __init__(self, error_code: str, message: str) -> None:
            super().__init__()
            self._error_code = error_code
            self._message = message

        def delete_objects(self, **kwargs: Any) -> dict[str, Any]:
            self.delete_batch_calls.append(kwargs)
            raise ClientError(
                {"Error": {"Code": self._error_code, "Message": self._message}},
                "DeleteObjects",
            )

    fake = _SupabaseFakeS3Client("InvalidRequest", "must have required property 'Body'")
    storage = S3ObjectStorage(
        endpoint_url="https://example.storage.supabase.co/storage/v1/s3",
        bucket="provena-assets",
        region="ap-southeast-1",
        access_key_id="ak-test",
        secret_access_key="sk-test",  # noqa: S106
        client=fake,
    )
    for name in ("a.pdf", "b.pdf", "c.pdf"):
        await storage.put_stream(
            f"workspaces/ws-1/{name}", BytesIO(b"x"), content_type="application/pdf"
        )
    await storage.put_stream(
        "workspaces/ws-10/keep.pdf", BytesIO(b"k"), content_type="application/pdf"
    )

    with patch("provena.storage.s3.logger.warning") as warn_mock:
        deleted = await storage.delete_prefix("workspaces/ws-1/")

    assert deleted == 3
    # Batch tried once, then switched to single delete_object for all 3 keys across 2 pages.
    assert len(fake.delete_batch_calls) == 1
    assert len(fake.delete_calls) == 3
    warn_mock.assert_called_once()
    assert not any(k.startswith("workspaces/ws-1/") for k in fake.objects)
    assert "workspaces/ws-10/keep.pdf" in fake.objects

    # Unrelated ClientError codes must still propagate loudly.
    denied = _SupabaseFakeS3Client("AccessDenied", "Forbidden")
    denied_storage = S3ObjectStorage(
        endpoint_url="https://example.storage.supabase.co/storage/v1/s3",
        bucket="provena-assets",
        region="ap-southeast-1",
        access_key_id="ak-test",
        secret_access_key="sk-test",  # noqa: S106
        client=denied,
    )
    await denied_storage.put_stream(
        "workspaces/ws-2/file.pdf", BytesIO(b"x"), content_type="application/pdf"
    )
    with pytest.raises(ClientError):
        await denied_storage.delete_prefix("workspaces/ws-2/")
