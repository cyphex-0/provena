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


def _make_settings(
    tmp_path: Path,
    db_url: str,
    *,
    upload_strategy: str = "direct_backend",
    storage_backend: str = "local",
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
        "AUTH_TRANSPORT": "bearer",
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
async def test_direct_upload_preflight_dedup_conflict_and_corrupt_cleanup(  # noqa: PLR0915
    tmp_path: Path,
    db_engine: AsyncEngine,
) -> None:
    db_url = resolve_test_database_url()
    settings = _make_settings(tmp_path, db_url, upload_strategy="direct_backend")
    storage = LocalObjectStorage(tmp_path)
    app = create_app(settings, engine=db_engine, storage=storage)
    factory = create_session_factory(db_engine)

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
    ):
        headers, ws_id = await _create_session_and_workspace(client)

        # 1. Preflight ok on fresh file
        sha_v1 = hashlib.sha256(MINIMAL_VALID_PDF).hexdigest()
        pf_ok = await client.post(
            f"/api/v1/workspaces/{ws_id}/documents/preflight",
            json={
                "files": [
                    {
                        "filename": "policy.pdf",
                        "size_bytes": len(MINIMAL_VALID_PDF),
                        "content_sha256": sha_v1,
                    }
                ]
            },
            headers=headers,
        )
        assert pf_ok.status_code == 200
        assert pf_ok.json()["results"][0]["status"] == "ok"

        # 2. Direct upload creates Document + BackgroundJob(status='queued')
        up1 = await client.post(
            f"/api/v1/workspaces/{ws_id}/documents/upload",
            files={"file": ("policy.pdf", MINIMAL_VALID_PDF, "application/pdf")},
            headers=headers,
        )
        assert up1.status_code == 201
        doc1_id = up1.json()["document"]["id"]
        job1_id = up1.json()["job_id"]

        async with factory() as session:
            job = await session.get(BackgroundJob, UUID(job1_id))
            assert job is not None
            assert job.status == "queued"
            assert job.job_type == "ingest_document"

        # 3. Preflight reports duplicate_skip
        pf_dup = await client.post(
            f"/api/v1/workspaces/{ws_id}/documents/preflight",
            json={
                "files": [
                    {
                        "filename": "policy_copy.pdf",
                        "size_bytes": len(MINIMAL_VALID_PDF),
                        "content_sha256": sha_v1,
                    }
                ]
            },
            headers=headers,
        )
        assert pf_dup.status_code == 200
        assert pf_dup.json()["results"][0]["status"] == "duplicate_skip"
        assert pf_dup.json()["results"][0]["matched_document_id"] == doc1_id

        # 4. Exact SHA-256 duplicate rejected with DUPLICATE_SKIPPED
        up_dup = await client.post(
            f"/api/v1/workspaces/{ws_id}/documents/upload",
            files={"file": ("policy_copy.pdf", MINIMAL_VALID_PDF, "application/pdf")},
            headers=headers,
        )
        assert up_dup.status_code == 409
        assert up_dup.json()["code"] == "DUPLICATE_SKIPPED"

        # 5. Same filename + different bytes -> VERSION_CONFLICT
        sha_v2 = hashlib.sha256(MINIMAL_VALID_PDF_V2).hexdigest()
        pf_conf = await client.post(
            f"/api/v1/workspaces/{ws_id}/documents/preflight",
            json={
                "files": [
                    {
                        "filename": "policy.pdf",
                        "size_bytes": len(MINIMAL_VALID_PDF_V2),
                        "content_sha256": sha_v2,
                    }
                ]
            },
            headers=headers,
        )
        assert pf_conf.status_code == 200
        assert pf_conf.json()["results"][0]["status"] == "version_conflict"
        assert pf_conf.json()["results"][0]["matched_document_id"] == doc1_id

        up_conf = await client.post(
            f"/api/v1/workspaces/{ws_id}/documents/upload",
            files={"file": ("policy.pdf", MINIMAL_VALID_PDF_V2, "application/pdf")},
            headers=headers,
        )
        assert up_conf.status_code == 409
        assert up_conf.json()["code"] == "VERSION_CONFLICT"

        # 6. Resolve conflict with supersede -> creates document_relations edge
        up_sup = await client.post(
            f"/api/v1/workspaces/{ws_id}/documents/upload",
            files={"file": ("policy.pdf", MINIMAL_VALID_PDF_V2, "application/pdf")},
            data={"resolution": "supersede", "matched_document_id": doc1_id},
            headers=headers,
        )
        assert up_sup.status_code == 201
        doc2_id = up_sup.json()["document"]["id"]
        assert doc1_id in up_sup.json()["document"]["supersedes_document_ids"]

        async with factory() as session:
            rel_count = int(
                (
                    await session.execute(
                        select(func.count(DocumentRelation.id)).where(
                            DocumentRelation.source_document_id == UUID(doc2_id),
                            DocumentRelation.target_document_id == UUID(doc1_id),
                            DocumentRelation.relation_type == "supersedes",
                        )
                    )
                ).scalar_one()
            )
            assert rel_count == 1

        # 7. Spoofed EXE renamed .pdf and corrupt PDF rejected cleanly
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

        # 8. UPLOAD_STRATEGY mismatch returns clean 422 VALIDATION_ERROR
        mismatch = await client.post(
            f"/api/v1/workspaces/{ws_id}/documents/upload-url",
            json={"filename": "a.pdf", "size_bytes": 100},
            headers=headers,
        )
        assert mismatch.status_code == 422
        assert mismatch.json()["code"] == "VALIDATION_ERROR"

    await _cleanup_workspace_rows(db_engine)


@pytest.mark.asyncio
async def test_presigned_s3_upload_url_and_commit_guards(
    tmp_path: Path,
    db_engine: AsyncEngine,
) -> None:
    db_url = resolve_test_database_url()
    settings = _make_settings(
        tmp_path, db_url, upload_strategy="presigned_s3", storage_backend="s3"
    )
    fake_s3 = _FakeS3Storage()
    app = create_app(settings, engine=db_engine, storage=fake_s3)

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
    ):
        headers, ws_id = await _create_session_and_workspace(client)

        # Request presigned URL with safe headers
        url_resp = await client.post(
            f"/api/v1/workspaces/{ws_id}/documents/upload-url",
            json={"filename": "report.pdf", "size_bytes": len(MINIMAL_VALID_PDF)},
            headers=headers,
        )
        assert url_resp.status_code == 200
        body = url_resp.json()
        storage_key = body["storage_key"]
        assert body["headers"]["Content-Type"] == "application/pdf"
        assert body["headers"]["Content-Disposition"].startswith("inline;")

        # Wrong prefix rejected before touching storage
        bad_prefix = await client.post(
            f"/api/v1/workspaces/{ws_id}/documents/commit-upload",
            json={"storage_key": "workspaces/other/documents/x/a.pdf", "filename": "a.pdf"},
            headers=headers,
        )
        assert bad_prefix.status_code == 422
        assert bad_prefix.json()["code"] == "VALIDATION_ERROR"

        # Upload invalid object -> commit deletes rejected object immediately
        fake_s3.objects[storage_key] = (b"MZ\x90\x00", "application/pdf", "inline")
        bad_commit = await client.post(
            f"/api/v1/workspaces/{ws_id}/documents/commit-upload",
            json={"storage_key": storage_key, "filename": "report.pdf"},
            headers=headers,
        )
        assert bad_commit.status_code == 415
        assert storage_key not in fake_s3.objects
        assert storage_key in fake_s3.deleted_keys

        # Upload valid PDF -> commit succeeds
        fake_s3.objects[storage_key] = (MINIMAL_VALID_PDF, "application/pdf", "inline")
        ok_commit = await client.post(
            f"/api/v1/workspaces/{ws_id}/documents/commit-upload",
            json={"storage_key": storage_key, "filename": "report.pdf", "tags": ["finance"]},
            headers=headers,
        )
        assert ok_commit.status_code == 201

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
async def test_library_list_patch_bulk_delete_and_load_sample_demo_shield(  # noqa: PLR0915
    tmp_path: Path,
    db_engine: AsyncEngine,
) -> None:
    db_url = resolve_test_database_url()
    settings = _make_settings(tmp_path, db_url, upload_strategy="direct_backend")
    storage = LocalObjectStorage(tmp_path)
    await run_seed(settings=settings, engine=db_engine, storage=storage)

    app = create_app(settings, engine=db_engine, storage=storage)
    factory = create_session_factory(db_engine)

    async with factory() as session:
        demo_ws = (
            await session.execute(select(Workspace).where(Workspace.is_demo.is_(True)))
        ).scalar_one()
        demo_ws_id = str(demo_ws.id)
        demo_doc_count = int(
            (
                await session.execute(
                    select(func.count(Document.id)).where(Document.workspace_id == demo_ws.id)
                )
            ).scalar_one()
        )
        demo_case_count = int(
            (
                await session.execute(
                    select(func.count(EvalCase.id))
                    .join(EvalDataset, EvalDataset.id == EvalCase.dataset_id)
                    .where(EvalDataset.workspace_id == demo_ws.id)
                )
            ).scalar_one()
        )

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
    ):
        headers, ws_id = await _create_session_and_workspace(client)

        # Demo workspace blocks mutations with 403 DEMO_READ_ONLY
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
        ]:
            resp = await client.request(method, path, headers=headers, **kwargs)
            assert resp.status_code == 403
            assert resp.json()["code"] == "DEMO_READ_ONLY"

        # load-sample clones docs, pages, assets, chunks, embeddings, relations, eval cases
        with patch("provena.providers.router.ModelRouter") as mock_router:
            clone1 = await client.post(
                f"/api/v1/workspaces/{ws_id}/load-sample",
                headers=headers,
            )
            assert clone1.status_code == 200
            c1 = clone1.json()
            assert c1["cloned_documents"] == demo_doc_count
            assert c1["cloned_eval_cases"] == demo_case_count
            assert c1["reindex_required"] is False
            mock_router.assert_not_called()

        # Verify zero eval_runs/eval_results cloned & asset/render keys isolated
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
            cloned_docs = (
                (
                    await session.execute(
                        select(Document).where(Document.workspace_id == target_uuid)
                    )
                )
                .scalars()
                .all()
            )
            for d in cloned_docs:
                assert d.original_storage_key.startswith(f"workspaces/{ws_id}/documents/")
            cloned_assets = (
                (
                    await session.execute(
                        select(DocumentAsset).where(DocumentAsset.workspace_id == target_uuid)
                    )
                )
                .scalars()
                .all()
            )
            for a in cloned_assets:
                assert a.storage_key.startswith(f"workspaces/{ws_id}/documents/")
            cloned_pages = (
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

        # Repeat load-sample is idempotent
        clone2 = await client.post(
            f"/api/v1/workspaces/{ws_id}/load-sample",
            headers=headers,
        )
        assert clone2.status_code == 200
        assert clone2.json()["cloned_documents"] == 0
        assert clone2.json()["skipped_documents"] == demo_doc_count
        assert clone2.json()["cloned_eval_datasets"] == 0

        # List with search/filter/pagination/facets
        listed = await client.get(
            f"/api/v1/workspaces/{ws_id}/documents",
            params={"q": "BRPD_%", "page": 1, "page_size": 10},
            headers=headers,
        )
        assert listed.status_code == 200
        assert listed.json()["total"] == 0  # escaped % matches literal % only

        listed_all = await client.get(
            f"/api/v1/workspaces/{ws_id}/documents",
            headers=headers,
        )
        assert listed_all.status_code == 200
        assert listed_all.json()["total"] == demo_doc_count
        items = listed_all.json()["items"]
        first_doc_id = items[0]["id"]
        second_doc_id = items[1]["id"]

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

        # Bulk add_tag
        bulk_tag = await client.post(
            f"/api/v1/workspaces/{ws_id}/documents/bulk",
            json={
                "action": "add_tag",
                "document_ids": [first_doc_id, second_doc_id],
                "tag": "bulk-ok",
            },
            headers=headers,
        )
        assert bulk_tag.status_code == 200
        assert bulk_tag.json()["affected_count"] == 2

        # Bulk delete_selected
        bulk_del = await client.post(
            f"/api/v1/workspaces/{ws_id}/documents/bulk",
            json={"action": "delete_selected", "document_ids": [first_doc_id]},
            headers=headers,
        )
        assert bulk_del.status_code == 200
        assert bulk_del.json()["affected_count"] == 1

        # Single delete removes storage + DB cascade
        del_resp = await client.delete(f"/api/v1/documents/{second_doc_id}", headers=headers)
        assert del_resp.status_code == 200
        assert del_resp.json()["deleted"] is True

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
