from __future__ import annotations

import base64
import hashlib
import json
import secrets
from typing import TYPE_CHECKING, Any
from unittest.mock import patch
from uuid import UUID, uuid4

import httpx
import pytest
from seed.seed_demo import run_seed
from sqlalchemy import func, select, text

from provena.core.config import Settings
from provena.db.models.document import (
    ChunkEmbedding,
    Document,
    DocumentAsset,
    DocumentChunk,
    DocumentPage,
    DocumentRelation,
)
from provena.db.models.eval import EvalCase, EvalDataset, EvalRun
from provena.db.models.ops import BackgroundJob
from provena.db.models.workspace import EmbeddingProfile, Workspace
from provena.db.session import create_session_factory
from provena.demo.cloner import _remap_expected_sources
from provena.ingestion.validation import build_safe_object_headers
from provena.main import create_app
from provena.storage.base import (
    DEFAULT_STREAM_CHUNK_SIZE,
    ObjectMetadata,
    ObjectStorage,
    PresignedDownload,
    PresignedUpload,
    StreamData,
)
from provena.storage.local import LocalObjectStorage
from tests.integration.conftest import resolve_test_database_url

if TYPE_CHECKING:
    from collections.abc import AsyncIterator
    from pathlib import Path

    from sqlalchemy.ext.asyncio import AsyncEngine

pytestmark = pytest.mark.integration

MINIMAL_VALID_PDF = (
    b"%PDF-1.4\n"
    b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n"
    b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n"
    b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] >> endobj\n"
    b"xref\n0 4\n0000000000 65535 f \n0000000009 00000 n \n"
    b"0000000058 00000 n \n0000000115 00000 n \n"
    b"trailer << /Size 4 /Root 1 0 R >>\nstartxref\n182\n%%EOF\n"
)

MINIMAL_VALID_PDF_V2 = (
    b"%PDF-1.4\n"
    b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n"
    b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n"
    b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 300 300] >> endobj\n"
    b"xref\n0 4\n0000000000 65535 f \n0000000009 00000 n \n"
    b"0000000058 00000 n \n0000000115 00000 n \n"
    b"trailer << /Size 4 /Root 1 0 R >>\nstartxref\n182\n%%EOF\n"
)

MINIMAL_VALID_PDF_V3 = (
    b"%PDF-1.4\n"
    b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n"
    b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n"
    b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 400 400] >> endobj\n"
    b"xref\n0 4\n0000000000 65535 f \n0000000009 00000 n \n"
    b"0000000058 00000 n \n0000000115 00000 n \n"
    b"trailer << /Size 4 /Root 1 0 R >>\nstartxref\n182\n%%EOF\n"
)


class _FakeS3Storage(ObjectStorage):
    """In-memory mock ObjectStorage supporting presign_put for presigned_s3 tests."""

    def __init__(self) -> None:
        self.objects: dict[str, tuple[bytes, str, str | None]] = {}
        self.deleted_keys: list[str] = []

    async def put_stream(
        self,
        key: str,
        data: StreamData,
        *,
        content_type: str,
        content_disposition: str | None = None,
    ) -> ObjectMetadata:
        buf = bytearray()
        if hasattr(data, "__aiter__"):
            async for chunk in data:
                buf.extend(chunk)
        else:
            buf.extend(data.read())
        payload = bytes(buf)
        self.objects[key] = (payload, content_type, content_disposition)
        return ObjectMetadata(
            key=key,
            size_bytes=len(payload),
            content_type=content_type,
            content_disposition=content_disposition,
        )

    async def get_stream(
        self,
        key: str,
        *,
        chunk_size: int = DEFAULT_STREAM_CHUNK_SIZE,
    ) -> AsyncIterator[bytes]:
        if key not in self.objects:
            raise FileNotFoundError(key)
        payload = self.objects[key][0]
        for i in range(0, len(payload), chunk_size):
            yield payload[i : i + chunk_size]

    async def get_bytes(self, key: str) -> bytes:
        if key not in self.objects:
            raise FileNotFoundError(key)
        return self.objects[key][0]

    async def head(self, key: str) -> ObjectMetadata | None:
        entry = self.objects.get(key)
        if entry is None:
            return None
        payload, ct, cd = entry
        return ObjectMetadata(
            key=key,
            size_bytes=len(payload),
            content_type=ct,
            content_disposition=cd,
        )

    async def delete(self, key: str) -> None:
        self.deleted_keys.append(key)
        self.objects.pop(key, None)

    async def delete_prefix(self, prefix: str) -> int:
        keys = [k for k in self.objects if k.startswith(prefix)]
        for k in keys:
            self.objects.pop(k, None)
            self.deleted_keys.append(k)
        return len(keys)

    async def presign_put(
        self,
        key: str,
        *,
        content_type: str,
        content_disposition: str | None = None,
        expires_in: int,
    ) -> PresignedUpload:
        headers: dict[str, str] = {"Content-Type": content_type}
        if content_disposition is not None:
            headers["Content-Disposition"] = content_disposition
        return PresignedUpload(
            url=f"https://fake-s3.local/{key}",
            storage_key=key,
            expires_in=expires_in,
            headers=headers,
        )

    async def presign_get(
        self,
        key: str,
        *,
        expires_in: int,
        content_type: str | None = None,
    ) -> PresignedDownload:
        return PresignedDownload(
            url=f"https://fake-s3.local/{key}",
            expires_in=expires_in,
            content_type=content_type,
        )


def _make_settings(  # noqa: PLR0913
    tmp_path: Path,
    db_url: str,
    *,
    upload_strategy: str = "direct_backend",
    storage_backend: str = "local",
    auth_transport: str = "bearer",
    max_upload_size_mb: int = 50,
    presign_expires_seconds: int = 900,
) -> Settings:
    kek_b64 = base64.b64encode(secrets.token_bytes(32)).decode("ascii")
    kwargs: dict[str, Any] = {
        "APP_ENV": "test",
        "PUBLIC_FRONTEND_ORIGIN": "http://localhost:3000",
        "PUBLIC_BACKEND_ORIGIN": "http://localhost:8000",
        "DATABASE_URL": db_url,
        "DATABASE_URL_DIRECT": db_url,
        "DB_POOL_MODE": "pgbouncer",
        "DB_SSL_MODE": "disable",
        "STORAGE_BACKEND": storage_backend,
        "UPLOAD_STRATEGY": upload_strategy,
        "PRESIGN_EXPIRES_SECONDS": presign_expires_seconds,
        "MAX_UPLOAD_SIZE_MB": max_upload_size_mb,
        "AUTH_TRANSPORT": auth_transport,
        "COOKIE_SECURE": False,
        "BYOK_KEK_KEYS": json.dumps({"v1": kek_b64}),
        "BYOK_ACTIVE_KEK_VERSION": "v1",
        "BYOK_FINGERPRINT_KEY": "f" * 32,
        "ARGON2_MEMORY_COST_KIB": 8192,
        "ARGON2_TIME_COST": 1,
        "ARGON2_PARALLELISM": 1,
        "TURNSTILE_MODE": "off",
    }
    if storage_backend == "local":
        kwargs["LOCAL_STORAGE_PATH"] = str(tmp_path)
        kwargs["ASSET_URL_SIGNING_KEY"] = "a" * 32
    else:
        kwargs["S3_ENDPOINT_URL"] = "https://fake-s3.local"
        kwargs["S3_BUCKET"] = "provena-test"
        kwargs["S3_REGION"] = "us-east-1"
        kwargs["S3_ACCESS_KEY_ID"] = "test-key"
        kwargs["S3_SECRET_ACCESS_KEY"] = "test-secret"  # noqa: S105
        kwargs["S3_ADDRESSING_STYLE"] = "path"
    return Settings(**kwargs)


async def _create_session_and_workspace(
    client: httpx.AsyncClient,
) -> tuple[dict[str, str], str]:
    sess_resp = await client.post("/api/v1/auth/session")
    assert sess_resp.status_code in {200, 201}
    token = sess_resp.json()["session_token"]
    headers = {"Authorization": f"Bearer {token}"}
    ws_resp = await client.post(
        "/api/v1/workspaces",
        json={"name": f"Test WS {uuid4().hex[:6]}"},
        headers=headers,
    )
    assert ws_resp.status_code == 201
    return headers, ws_resp.json()["id"]


async def _cleanup_workspace_rows(engine: AsyncEngine) -> None:
    factory = create_session_factory(engine)
    async with factory() as session, session.begin():
        await session.execute(text("TRUNCATE TABLE workspaces, users CASCADE"))


@pytest.mark.asyncio
async def test_direct_upload_preflight_dedup_conflict_and_cleanup(  # noqa: PLR0915
    tmp_path: Path,
    db_engine: AsyncEngine,
) -> None:
    db_url = resolve_test_database_url()
    settings = _make_settings(
        tmp_path,
        db_url,
        upload_strategy="direct_backend",
        max_upload_size_mb=1,
    )
    storage = LocalObjectStorage(tmp_path)
    app = create_app(settings, engine=db_engine, storage=storage, start_job_runner=False)
    factory = create_session_factory(db_engine)

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
    ):
        headers, ws_id = await _create_session_and_workspace(client)
        headers_other, ws_other_id = await _create_session_and_workspace(client)

        # 1. Preflight accepts contract content_type + uppercase SHA-256 and returns limits
        sha_v1 = hashlib.sha256(MINIMAL_VALID_PDF).hexdigest()
        pf_ok = await client.post(
            f"/api/v1/workspaces/{ws_id}/documents/preflight",
            json={
                "files": [
                    {
                        "filename": "policy.pdf",
                        "content_type": "application/pdf",
                        "size_bytes": len(MINIMAL_VALID_PDF),
                        "content_sha256": sha_v1.upper(),
                    }
                ]
            },
            headers=headers,
        )
        assert pf_ok.status_code == 200
        pf_body = pf_ok.json()
        assert pf_body["max_upload_size_mb"] == 1
        assert pf_body["max_files_per_batch"] == settings.MAX_FILES_PER_BATCH
        assert pf_body["results"][0]["status"] == "ok"

        # Preflight rejects disallowed extension (.exe)
        pf_exe = await client.post(
            f"/api/v1/workspaces/{ws_id}/documents/preflight",
            json={"files": [{"filename": "bad.exe", "size_bytes": 100}]},
            headers=headers,
        )
        assert pf_exe.status_code == 415
        assert pf_exe.json()["code"] == "UNSUPPORTED_FILE_TYPE"

        # 2. Direct upload returns 202 Accepted and creates Document + BackgroundJob(queued)
        up1 = await client.post(
            f"/api/v1/workspaces/{ws_id}/documents/upload",
            files={"file": ("policy.pdf", MINIMAL_VALID_PDF, "application/pdf")},
            headers=headers,
        )
        assert up1.status_code == 202
        doc1_id = up1.json()["document"]["id"]
        job1_id = up1.json()["job_id"]

        async with factory() as session:
            job = await session.get(BackgroundJob, UUID(job1_id))
            assert job is not None
            assert job.status == "queued"
            assert job.job_type == "ingest_document"

        # 3. Failed & cancelled docs do NOT trigger dedup or version conflict
        failed_sha = hashlib.sha256(MINIMAL_VALID_PDF_V3).hexdigest()
        async with factory() as session, session.begin():
            session.add(
                Document(
                    id=uuid4(),
                    workspace_id=UUID(ws_id),
                    filename="retry_me.pdf",
                    sanitized_filename="retry_me.pdf",
                    content_sha256=failed_sha,
                    mime_type="application/pdf",
                    doc_type="digital",
                    size_bytes=len(MINIMAL_VALID_PDF_V3),
                    page_count=1,
                    status="failed",
                    tags=[],
                    date_source="auto",
                    original_storage_key=f"workspaces/{ws_id}/documents/failed/retry_me.pdf",
                )
            )
        pf_retry = await client.post(
            f"/api/v1/workspaces/{ws_id}/documents/preflight",
            json={
                "files": [
                    {
                        "filename": "retry_me.pdf",
                        "size_bytes": len(MINIMAL_VALID_PDF_V3),
                        "content_sha256": failed_sha,
                    }
                ]
            },
            headers=headers,
        )
        assert pf_retry.status_code == 200
        assert pf_retry.json()["results"][0]["status"] == "ok"

        up_retry = await client.post(
            f"/api/v1/workspaces/{ws_id}/documents/upload",
            files={"file": ("retry_me.pdf", MINIMAL_VALID_PDF_V3, "application/pdf")},
            headers=headers,
        )
        assert up_retry.status_code == 202

        # 4. Exact SHA-256 duplicate (including uppercase in preflight) -> DUPLICATE_SKIPPED
        pf_dup = await client.post(
            f"/api/v1/workspaces/{ws_id}/documents/preflight",
            json={
                "files": [
                    {
                        "filename": "policy_copy.pdf",
                        "size_bytes": len(MINIMAL_VALID_PDF),
                        "content_sha256": sha_v1.upper(),
                    }
                ]
            },
            headers=headers,
        )
        assert pf_dup.status_code == 200
        assert pf_dup.json()["results"][0]["status"] == "duplicate_skip"
        assert pf_dup.json()["results"][0]["matched_document_id"] == doc1_id

        ws_dir = tmp_path / "workspaces" / ws_id / "documents"
        files_before_dup = set(ws_dir.rglob("*"))
        up_dup = await client.post(
            f"/api/v1/workspaces/{ws_id}/documents/upload",
            files={"file": ("policy_copy.pdf", MINIMAL_VALID_PDF, "application/pdf")},
            headers=headers,
        )
        assert up_dup.status_code == 409
        assert up_dup.json()["code"] == "DUPLICATE_SKIPPED"
        assert set(ws_dir.rglob("*")) == files_before_dup

        # 5. Same filename + different bytes -> VERSION_CONFLICT
        up_conf = await client.post(
            f"/api/v1/workspaces/{ws_id}/documents/upload",
            files={"file": ("policy.pdf", MINIMAL_VALID_PDF_V2, "application/pdf")},
            headers=headers,
        )
        assert up_conf.status_code == 409
        assert up_conf.json()["code"] == "VERSION_CONFLICT"
        assert up_conf.json()["details"]["matched_document_id"] == doc1_id

        # Cross-workspace matched_document_id rejected on supersede
        other_up = await client.post(
            f"/api/v1/workspaces/{ws_other_id}/documents/upload",
            files={"file": ("other.pdf", MINIMAL_VALID_PDF, "application/pdf")},
            headers=headers_other,
        )
        assert other_up.status_code == 202
        other_doc_id = other_up.json()["document"]["id"]

        cross_sup = await client.post(
            f"/api/v1/workspaces/{ws_id}/documents/upload",
            files={"file": ("policy.pdf", MINIMAL_VALID_PDF_V2, "application/pdf")},
            data={"resolution": "supersede", "matched_document_id": other_doc_id},
            headers=headers,
        )
        assert cross_sup.status_code == 422

        # 6a. Resolve conflict with keep_separate -> no supersedes edge
        up_sep = await client.post(
            f"/api/v1/workspaces/{ws_id}/documents/upload",
            files={"file": ("policy.pdf", MINIMAL_VALID_PDF_V2, "application/pdf")},
            data={"resolution": "keep_separate"},
            headers=headers,
        )
        assert up_sep.status_code == 202
        assert up_sep.json()["document"]["supersedes_document_ids"] == []

        # 6b. Resolve conflict with supersede -> creates document_relations edge
        pdf_v4 = MINIMAL_VALID_PDF_V2.replace(b"300 300", b"350 350")
        up_sup = await client.post(
            f"/api/v1/workspaces/{ws_id}/documents/upload",
            files={"file": ("policy.pdf", pdf_v4, "application/pdf")},
            data={"resolution": "supersede", "matched_document_id": doc1_id},
            headers=headers,
        )
        assert up_sup.status_code == 202
        doc_sup_id = up_sup.json()["document"]["id"]
        assert doc1_id in up_sup.json()["document"]["supersedes_document_ids"]

        async with factory() as session:
            rel_count = int(
                (
                    await session.execute(
                        select(func.count(DocumentRelation.id)).where(
                            DocumentRelation.source_document_id == UUID(doc_sup_id),
                            DocumentRelation.target_document_id == UUID(doc1_id),
                            DocumentRelation.relation_type == "supersedes",
                        )
                    )
                ).scalar_one()
            )
            assert rel_count == 1

        # 7. Oversized streaming upload (>1 MB) rejected with 413 and zero orphan files
        files_before_big = set(ws_dir.rglob("*"))
        big_pdf = MINIMAL_VALID_PDF + (b"0" * (1024 * 1024 + 10_000))
        up_big = await client.post(
            f"/api/v1/workspaces/{ws_id}/documents/upload",
            files={"file": ("huge.pdf", big_pdf, "application/pdf")},
            headers=headers,
        )
        assert up_big.status_code == 413
        assert up_big.json()["code"] == "FILE_TOO_LARGE"
        assert set(ws_dir.rglob("*")) == files_before_big

        # 8. Spoofed EXE and corrupt PDF rejected cleanly with zero orphan files
        up_spoof = await client.post(
            f"/api/v1/workspaces/{ws_id}/documents/upload",
            files={"file": ("evil.pdf", b"MZ\x90\x00\x03\x00", "application/pdf")},
            headers=headers,
        )
        assert up_spoof.status_code == 415
        assert up_spoof.json()["code"] == "UNSUPPORTED_FILE_TYPE"

        up_corrupt = await client.post(
            f"/api/v1/workspaces/{ws_id}/documents/upload",
            files={"file": ("broken.pdf", b"%PDF-1.4\nnot valid", "application/pdf")},
            headers=headers,
        )
        assert up_corrupt.status_code == 422
        assert up_corrupt.json()["code"] == "ENCRYPTED_OR_CORRUPTED_FILE"
        assert set(ws_dir.rglob("*")) == files_before_big

        # 9. UPLOAD_STRATEGY mismatch returns clean 422 VALIDATION_ERROR with strategy detail
        mismatch = await client.post(
            f"/api/v1/workspaces/{ws_id}/documents/upload-url",
            json={"filename": "a.pdf", "size_bytes": 100},
            headers=headers,
        )
        assert mismatch.status_code == 422
        assert mismatch.json()["code"] == "VALIDATION_ERROR"
        assert mismatch.json()["details"]["upload_strategy"] == "direct_backend"

    await _cleanup_workspace_rows(db_engine)


@pytest.mark.asyncio
async def test_presigned_s3_upload_url_and_commit_guards(  # noqa: PLR0915
    tmp_path: Path,
    db_engine: AsyncEngine,
) -> None:
    db_url = resolve_test_database_url()
    settings = _make_settings(
        tmp_path,
        db_url,
        upload_strategy="presigned_s3",
        storage_backend="s3",
        presign_expires_seconds=600,
    )
    fake_s3 = _FakeS3Storage()
    app = create_app(settings, engine=db_engine, storage=fake_s3, start_job_runner=False)

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
    ):
        headers, ws_id = await _create_session_and_workspace(client)
        sha_v1 = hashlib.sha256(MINIMAL_VALID_PDF).hexdigest()

        # upload-url rejects disallowed extension (.exe)
        bad_url = await client.post(
            f"/api/v1/workspaces/{ws_id}/documents/upload-url",
            json={"filename": "evil.exe", "content_type": "application/pdf", "size_bytes": 100},
            headers=headers,
        )
        assert bad_url.status_code == 415
        assert bad_url.json()["code"] == "UNSUPPORTED_FILE_TYPE"

        # upload-url accepts contract payload and honors PRESIGN_EXPIRES_SECONDS
        url_resp = await client.post(
            f"/api/v1/workspaces/{ws_id}/documents/upload-url",
            json={
                "filename": "report.pdf",
                "content_type": "application/pdf",
                "size_bytes": len(MINIMAL_VALID_PDF),
                "content_sha256": sha_v1,
            },
            headers=headers,
        )
        assert url_resp.status_code == 200
        body = url_resp.json()
        storage_key = body["storage_key"]
        assert body["expires_in"] == 600
        expected_headers = build_safe_object_headers("report.pdf", "digital")
        assert body["headers"]["Content-Type"] == expected_headers["Content-Type"]
        assert body["headers"]["Content-Disposition"] == expected_headers["Content-Disposition"]

        # Wrong prefix rejected before touching storage
        bad_prefix = await client.post(
            f"/api/v1/workspaces/{ws_id}/documents/commit-upload",
            json={"storage_key": "workspaces/other/documents/x/a.pdf", "filename": "a.pdf"},
            headers=headers,
        )
        assert bad_prefix.status_code == 422

        # Wrong stored Content-Type metadata rejected and deleted immediately
        fake_s3.objects[storage_key] = (MINIMAL_VALID_PDF, "text/html", "inline")
        bad_ct = await client.post(
            f"/api/v1/workspaces/{ws_id}/documents/commit-upload",
            json={"storage_key": storage_key, "filename": "report.pdf"},
            headers=headers,
        )
        assert bad_ct.status_code == 422
        assert storage_key not in fake_s3.objects

        # Wrong stored Content-Disposition mode rejected and deleted immediately
        fake_s3.objects[storage_key] = (
            MINIMAL_VALID_PDF,
            "application/pdf",
            'attachment; filename="report.pdf"',
        )
        bad_cd = await client.post(
            f"/api/v1/workspaces/{ws_id}/documents/commit-upload",
            json={"storage_key": storage_key, "filename": "report.pdf"},
            headers=headers,
        )
        assert bad_cd.status_code == 422
        assert storage_key not in fake_s3.objects

        # Mismatched declared size_bytes rejected and deleted
        fake_s3.objects[storage_key] = (
            MINIMAL_VALID_PDF,
            expected_headers["Content-Type"],
            expected_headers["Content-Disposition"],
        )
        bad_size = await client.post(
            f"/api/v1/workspaces/{ws_id}/documents/commit-upload",
            json={"storage_key": storage_key, "filename": "report.pdf", "size_bytes": 999},
            headers=headers,
        )
        assert bad_size.status_code == 422
        assert storage_key not in fake_s3.objects

        # Mismatched declared content_sha256 rejected and deleted
        fake_s3.objects[storage_key] = (
            MINIMAL_VALID_PDF,
            expected_headers["Content-Type"],
            expected_headers["Content-Disposition"],
        )
        bad_sha = await client.post(
            f"/api/v1/workspaces/{ws_id}/documents/commit-upload",
            json={
                "storage_key": storage_key,
                "filename": "report.pdf",
                "content_sha256": "0" * 64,
            },
            headers=headers,
        )
        assert bad_sha.status_code == 422
        assert storage_key not in fake_s3.objects

        # Spoofed magic bytes rejected and deleted
        fake_s3.objects[storage_key] = (
            b"MZ\x90\x00",
            expected_headers["Content-Type"],
            expected_headers["Content-Disposition"],
        )
        bad_commit = await client.post(
            f"/api/v1/workspaces/{ws_id}/documents/commit-upload",
            json={"storage_key": storage_key, "filename": "report.pdf"},
            headers=headers,
        )
        assert bad_commit.status_code == 415
        assert storage_key not in fake_s3.objects

        # Valid object -> commit returns 202 Accepted
        fake_s3.objects[storage_key] = (
            MINIMAL_VALID_PDF,
            expected_headers["Content-Type"],
            expected_headers["Content-Disposition"],
        )
        ok_commit = await client.post(
            f"/api/v1/workspaces/{ws_id}/documents/commit-upload",
            json={
                "storage_key": storage_key,
                "filename": "report.pdf",
                "size_bytes": len(MINIMAL_VALID_PDF),
                "content_sha256": sha_v1,
                "tags": ["finance"],
            },
            headers=headers,
        )
        assert ok_commit.status_code == 202

        # Duplicate SHA-256 rejected early at upload-url
        dup_url = await client.post(
            f"/api/v1/workspaces/{ws_id}/documents/upload-url",
            json={
                "filename": "copy.pdf",
                "size_bytes": len(MINIMAL_VALID_PDF),
                "content_sha256": sha_v1,
            },
            headers=headers,
        )
        assert dup_url.status_code == 409
        assert dup_url.json()["code"] == "DUPLICATE_SKIPPED"

        # Re-committing same storage_key rejected before reading/deleting
        re_commit = await client.post(
            f"/api/v1/workspaces/{ws_id}/documents/commit-upload",
            json={"storage_key": storage_key, "filename": "report.pdf"},
            headers=headers,
        )
        assert re_commit.status_code == 422
        assert storage_key in fake_s3.objects

        # direct_backend upload endpoint rejected in presigned_s3 mode
        mismatch = await client.post(
            f"/api/v1/workspaces/{ws_id}/documents/upload",
            files={"file": ("a.pdf", MINIMAL_VALID_PDF, "application/pdf")},
            headers=headers,
        )
        assert mismatch.status_code == 422

    await _cleanup_workspace_rows(db_engine)


@pytest.mark.asyncio
async def test_library_isolation_csrf_and_load_sample_completeness(  # noqa: PLR0915
    tmp_path: Path,
    db_engine: AsyncEngine,
) -> None:
    db_url = resolve_test_database_url()
    settings = _make_settings(tmp_path, db_url, upload_strategy="direct_backend")
    storage = LocalObjectStorage(tmp_path)
    await run_seed(settings=settings, engine=db_engine, storage=storage)

    app = create_app(settings, engine=db_engine, storage=storage, start_job_runner=False)
    factory = create_session_factory(db_engine)

    async with factory() as session:
        demo_ws = (
            await session.execute(select(Workspace).where(Workspace.is_demo.is_(True)))
        ).scalar_one()
        demo_ws_id = str(demo_ws.id)
        demo_doc_ids = list(
            (await session.execute(select(Document.id).where(Document.workspace_id == demo_ws.id)))
            .scalars()
            .all()
        )
        demo_asset_ids = {
            str(aid)
            for aid in (
                await session.execute(
                    select(DocumentAsset.id).where(DocumentAsset.workspace_id == demo_ws.id)
                )
            )
            .scalars()
            .all()
        }
        demo_case_count = int(
            (
                await session.execute(
                    select(func.count(EvalCase.id))
                    .join(EvalDataset, EvalDataset.id == EvalCase.dataset_id)
                    .where(EvalDataset.workspace_id == demo_ws.id)
                )
            ).scalar_one()
        )
        demo_doc_count = len(demo_doc_ids)

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
    ):
        headers, ws_id = await _create_session_and_workspace(client)
        headers_b, ws_b_id = await _create_session_and_workspace(client)

        # Demo workspace blocks mutations with 403 DEMO_READ_ONLY (incl. upload, patch, delete)
        for method, path, kwargs in [
            ("POST", f"/api/v1/workspaces/{demo_ws_id}/load-sample", {}),
            (
                "POST",
                f"/api/v1/workspaces/{demo_ws_id}/documents/preflight",
                {"json": {"files": [{"filename": "x.pdf", "size_bytes": 100}]}},
            ),
            (
                "POST",
                f"/api/v1/workspaces/{demo_ws_id}/documents/bulk",
                {"json": {"action": "add_tag", "document_ids": [str(uuid4())], "tag": "t"}},
            ),
            (
                "POST",
                f"/api/v1/workspaces/{demo_ws_id}/documents/upload",
                {"files": {"file": ("x.pdf", MINIMAL_VALID_PDF, "application/pdf")}},
            ),
            (
                "PATCH",
                f"/api/v1/documents/{demo_doc_ids[0]}",
                {"json": {"tags": ["hack"]}},
            ),
            ("DELETE", f"/api/v1/documents/{demo_doc_ids[0]}", {}),
        ]:
            resp = await client.request(method, path, headers=headers, **kwargs)
            assert resp.status_code == 403
            assert resp.json()["code"] == "DEMO_READ_ONLY"

        # load-sample clones docs, pages (with rewritten provena-asset links), assets, chunks,
        # embeddings, relations, and eval cases (zero runs, zero ModelRouter calls)
        with patch("provena.providers.router.ModelRouter") as mock_router:
            clone1 = await client.post(
                f"/api/v1/workspaces/{ws_id}/load-sample",
                headers=headers,
            )
            assert clone1.status_code == 200
            c1 = clone1.json()
            assert c1["cloned_documents"] == demo_doc_count
            assert c1["cloned_document_count"] == demo_doc_count
            assert len(c1["documents"]) == demo_doc_count
            assert c1["cloned_eval_cases"] == demo_case_count
            assert c1["reindex_required"] is False
            mock_router.assert_not_called()

        # Verify storage isolation, rewritten provena-asset links, and zero eval_runs
        async with factory() as session:
            target_uuid = UUID(ws_id)
            run_cnt = int(
                (
                    await session.execute(
                        select(func.count(EvalRun.id)).where(EvalRun.workspace_id == target_uuid)
                    )
                ).scalar_one()
            )
            assert run_cnt == 0

            cloned_assets = list(
                (
                    await session.execute(
                        select(DocumentAsset).where(DocumentAsset.workspace_id == target_uuid)
                    )
                )
                .scalars()
                .all()
            )
            cloned_asset_ids = {str(a.id) for a in cloned_assets}
            assert cloned_asset_ids.isdisjoint(demo_asset_ids)
            for a in cloned_assets:
                assert a.storage_key.startswith(f"workspaces/{ws_id}/documents/")
                assert await storage.head(a.storage_key) is not None

            cloned_pages = list(
                (
                    await session.execute(
                        select(DocumentPage).where(DocumentPage.workspace_id == target_uuid)
                    )
                )
                .scalars()
                .all()
            )
            for p in cloned_pages:
                if p.render_storage_key:
                    assert p.render_storage_key.startswith(f"workspaces/{ws_id}/documents/")
                    assert await storage.head(p.render_storage_key) is not None
                for old_id in demo_asset_ids:
                    assert f"provena-asset:{old_id}" not in p.markdown_content
            assert any(
                f"provena-asset:{aid}" in p.markdown_content
                for p in cloned_pages
                for aid in cloned_asset_ids
            )

            emb_cnt = int(
                (
                    await session.execute(
                        select(func.count(ChunkEmbedding.chunk_id)).where(
                            ChunkEmbedding.workspace_id == target_uuid
                        )
                    )
                ).scalar_one()
            )
            chunk_cnt = int(
                (
                    await session.execute(
                        select(func.count(DocumentChunk.id)).where(
                            DocumentChunk.workspace_id == target_uuid
                        )
                    )
                ).scalar_one()
            )
            assert emb_cnt == chunk_cnt > 0

        # Expected-source ID remapping helper handles document_id, doc_id, and document_ids
        old_doc_u = uuid4()
        new_doc_u = uuid4()
        remapped = _remap_expected_sources(
            [
                {
                    "document_id": str(old_doc_u),
                    "doc_id": str(old_doc_u),
                    "document_ids": [str(old_doc_u), "not-a-uuid"],
                    "pages": [1],
                }
            ],
            {old_doc_u: new_doc_u},
        )
        assert remapped[0]["document_id"] == str(new_doc_u)
        assert remapped[0]["doc_id"] == str(new_doc_u)
        assert remapped[0]["document_ids"] == [str(new_doc_u), "not-a-uuid"]

        # Repeat load-sample is idempotent
        clone2 = await client.post(
            f"/api/v1/workspaces/{ws_id}/load-sample",
            headers=headers,
        )
        assert clone2.status_code == 200
        assert clone2.json()["cloned_documents"] == 0
        assert clone2.json()["skipped_documents"] == demo_doc_count
        assert clone2.json()["cloned_eval_datasets"] == 0

        # List contract: escaped ILIKE, has_more, facets keys (status/doc_type/tags), page stats
        listed_escaped = await client.get(
            f"/api/v1/workspaces/{ws_id}/documents",
            params={"q": "BRPD_%", "page": 1, "page_size": 10},
            headers=headers,
        )
        assert listed_escaped.status_code == 200
        assert listed_escaped.json()["total"] == 0
        assert listed_escaped.json()["has_more"] is False

        listed_page = await client.get(
            f"/api/v1/workspaces/{ws_id}/documents",
            params={"sort": "filename_asc", "page": 1, "page_size": 2},
            headers=headers,
        )
        assert listed_page.status_code == 200
        lp = listed_page.json()
        assert lp["total"] == demo_doc_count
        assert lp["page_size"] == 2
        assert lp["has_more"] is True
        assert set(lp["facets"].keys()) == {"status", "doc_type", "tags"}
        assert "has_low_ocr_pages" in lp["items"][0]
        assert "ready_pages" in lp["items"][0]
        first_doc_id = lp["items"][0]["id"]
        second_doc_id = lp["items"][1]["id"]

        # Invalid status filter returns 422
        bad_status = await client.get(
            f"/api/v1/workspaces/{ws_id}/documents",
            params={"status": "not_a_real_status"},
            headers=headers,
        )
        assert bad_status.status_code == 422

        # Cross-owner isolation: session B gets 404 on session A workspace & documents
        for method, path, kwargs in [
            ("GET", f"/api/v1/workspaces/{ws_id}/documents", {}),
            (
                "POST",
                f"/api/v1/workspaces/{ws_id}/documents/preflight",
                {"json": {"files": [{"filename": "x.pdf", "size_bytes": 100}]}},
            ),
            (
                "POST",
                f"/api/v1/workspaces/{ws_id}/documents/upload",
                {"files": {"file": ("x.pdf", MINIMAL_VALID_PDF, "application/pdf")}},
            ),
            (
                "POST",
                f"/api/v1/workspaces/{ws_id}/documents/bulk",
                {"json": {"action": "add_tag", "document_ids": [first_doc_id], "tag": "x"}},
            ),
            ("POST", f"/api/v1/workspaces/{ws_id}/load-sample", {}),
            ("PATCH", f"/api/v1/documents/{first_doc_id}", {"json": {"tags": ["stolen"]}}),
            ("DELETE", f"/api/v1/documents/{first_doc_id}", {}),
        ]:
            resp = await client.request(method, path, headers=headers_b, **kwargs)
            assert resp.status_code == 404

        # Cross-workspace document_id in PATCH supersedes_document_ids rejected with 422
        ws_b_up = await client.post(
            f"/api/v1/workspaces/{ws_b_id}/documents/upload",
            files={"file": ("b.pdf", MINIMAL_VALID_PDF, "application/pdf")},
            headers=headers_b,
        )
        assert ws_b_up.status_code == 202
        ws_b_doc_id = ws_b_up.json()["document"]["id"]

        cross_patch = await client.patch(
            f"/api/v1/documents/{first_doc_id}",
            json={"supersedes_document_ids": [ws_b_doc_id]},
            headers=headers,
        )
        assert cross_patch.status_code == 422

        # PATCH tags, document_date (sets date_source='user'), supersedes
        patch_resp = await client.patch(
            f"/api/v1/documents/{first_doc_id}",
            json={
                "tags": ["reviewed", "banking"],
                "document_date": "2025-05-01",
                "supersedes_document_ids": [second_doc_id],
            },
            headers=headers,
        )
        assert patch_resp.status_code == 200
        assert patch_resp.json()["date_source"] == "user"
        assert second_doc_id in patch_resp.json()["supersedes_document_ids"]

        # Reject self-reference
        self_patch = await client.patch(
            f"/api/v1/documents/{first_doc_id}",
            json={"supersedes_document_ids": [first_doc_id]},
            headers=headers,
        )
        assert self_patch.status_code == 422

        # Bulk add_tag strictly scoped to workspace_id (ignores ws_b_doc_id)
        bulk_tag = await client.post(
            f"/api/v1/workspaces/{ws_id}/documents/bulk",
            json={
                "action": "add_tag",
                "document_ids": [first_doc_id, second_doc_id, ws_b_doc_id],
                "tag": "bulk-ok",
            },
            headers=headers,
        )
        assert bulk_tag.status_code == 200
        bt = bulk_tag.json()
        assert bt["affected_count"] == 2
        assert set(bt["document_ids"]) == {first_doc_id, second_doc_id}

        # Bulk delete_selected returns document_ids and removes storage + DB rows
        bulk_del = await client.post(
            f"/api/v1/workspaces/{ws_id}/documents/bulk",
            json={"action": "delete_selected", "document_ids": [first_doc_id, ws_b_doc_id]},
            headers=headers,
        )
        assert bulk_del.status_code == 200
        assert bulk_del.json()["affected_count"] == 1
        assert bulk_del.json()["document_ids"] == [first_doc_id]

        # Single delete removes storage + DB cascade
        async with factory() as session:
            doc2_key = (
                await session.execute(
                    select(Document.original_storage_key).where(Document.id == UUID(second_doc_id))
                )
            ).scalar_one()
        assert await storage.head(doc2_key) is not None
        del_resp = await client.delete(f"/api/v1/documents/{second_doc_id}", headers=headers)
        assert del_resp.status_code == 200
        assert del_resp.json()["deleted"] is True
        assert await storage.head(doc2_key) is None

        # load-sample sets reindex_required=True if target workspace has a different profile
        headers2, ws2_id = await _create_session_and_workspace(client)
        async with factory() as session, session.begin():
            other_profile = EmbeddingProfile(
                id=uuid4(),
                provider_id="test_provider",
                model_id="test-embed",
                dimensions=768,
                normalization_mode="native",
                space_key=f"other_space_{uuid4().hex[:6]}",
            )
            session.add(other_profile)
            await session.flush()
            ws2 = await session.get(Workspace, UUID(ws2_id))
            assert ws2 is not None
            ws2.embedding_profile_id = other_profile.id

        clone_diff = await client.post(
            f"/api/v1/workspaces/{ws2_id}/load-sample",
            headers=headers2,
        )
        assert clone_diff.status_code == 200
        assert clone_diff.json()["reindex_required"] is True

    await _cleanup_workspace_rows(db_engine)


@pytest.mark.asyncio
async def test_cookie_mode_csrf_blocks_missing_or_bad_origin(
    tmp_path: Path,
    db_engine: AsyncEngine,
) -> None:
    db_url = resolve_test_database_url()
    settings = _make_settings(
        tmp_path,
        db_url,
        upload_strategy="direct_backend",
        auth_transport="cookie",
    )
    storage = LocalObjectStorage(tmp_path)
    app = create_app(settings, engine=db_engine, storage=storage, start_job_runner=False)

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
    ):
        good_origin = {"Origin": "http://localhost:3000"}
        bad_origin = {"Origin": "https://evil.example"}

        sess_resp = await client.post("/api/v1/auth/session", headers=good_origin)
        assert sess_resp.status_code == 200
        ws_resp = await client.post(
            "/api/v1/workspaces",
            json={"name": "Cookie WS"},
            headers=good_origin,
        )
        assert ws_resp.status_code == 201
        ws_id = ws_resp.json()["id"]

        for path, kwargs in [
            (
                f"/api/v1/workspaces/{ws_id}/documents/preflight",
                {"json": {"files": [{"filename": "a.pdf", "size_bytes": 100}]}},
            ),
            (
                f"/api/v1/workspaces/{ws_id}/documents/upload",
                {"files": {"file": ("a.pdf", MINIMAL_VALID_PDF, "application/pdf")}},
            ),
            (f"/api/v1/workspaces/{ws_id}/load-sample", {}),
            (
                f"/api/v1/workspaces/{ws_id}/documents/bulk",
                {"json": {"action": "add_tag", "document_ids": [str(uuid4())], "tag": "t"}},
            ),
        ]:
            no_origin = await client.post(path, **kwargs)
            assert no_origin.status_code == 403
            assert no_origin.json()["code"] == "FORBIDDEN"

            evil = await client.post(path, headers=bad_origin, **kwargs)
            assert evil.status_code == 403
            assert evil.json()["code"] == "FORBIDDEN"

    await _cleanup_workspace_rows(db_engine)
