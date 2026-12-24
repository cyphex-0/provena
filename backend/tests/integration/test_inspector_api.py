from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import json
import secrets
import time
from typing import TYPE_CHECKING, Any
from unittest.mock import patch
from uuid import UUID, uuid4

import httpx
import pytest
from PIL import Image
from sqlalchemy import select

from provena.core.config import Settings
from provena.core.errors import ExportPdfFallbackRequiredError
from provena.core.logging import registered_secret
from provena.core.security import sign_resource_url_params
from provena.db.models.chat import Conversation, Message, MessageCitation
from provena.db.models.document import Document, DocumentAsset, DocumentChunk, DocumentPage
from provena.db.session import create_session_factory
from provena.ingestion.pdf_worker import PdfRenderedPage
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
from tests.unit._pdf_factory import PageSpec, TextLineSpec, build_synthetic_pdf

if TYPE_CHECKING:
    from collections.abc import AsyncIterator
    from pathlib import Path

    from sqlalchemy.ext.asyncio import AsyncEngine

pytestmark = pytest.mark.integration


def _make_settings(tmp_path: Path, db_url: str, **overrides: Any) -> Settings:
    kek = base64.b64encode(secrets.token_bytes(32)).decode("ascii")
    env: dict[str, Any] = {
        "APP_ENV": "test",
        "PUBLIC_FRONTEND_ORIGIN": "http://localhost:3000",
        "PUBLIC_BACKEND_ORIGIN": "http://localhost:8000",
        "DATABASE_URL": db_url,
        "DATABASE_URL_DIRECT": db_url,
        "DB_POOL_MODE": "pgbouncer",
        "DB_SSL_MODE": "disable",
        "STORAGE_BACKEND": "local",
        "LOCAL_STORAGE_PATH": str(tmp_path / "storage"),
        "UPLOAD_STRATEGY": "direct_backend",
        "PRESIGN_EXPIRES_SECONDS": 900,
        "AUTH_TRANSPORT": "bearer",
        "COOKIE_SECURE": "false",
        "BYOK_KEK_KEYS": json.dumps({"v1": kek}),
        "BYOK_ACTIVE_KEK_VERSION": "v1",
        "BYOK_FINGERPRINT_KEY": secrets.token_hex(32),
        "ASSET_URL_SIGNING_KEY": secrets.token_hex(32),
        "ARGON2_MEMORY_COST_KIB": 8192,
        "ARGON2_TIME_COST": 1,
        "ARGON2_PARALLELISM": 1,
    }
    env.update(overrides)
    return Settings(**env)


def _tiny_png_bytes() -> bytes:
    buf = io.BytesIO()
    img = Image.new("RGB", (8, 8), color=(32, 96, 160))
    img.save(buf, format="PNG")
    return buf.getvalue()


class _FakeS3Storage(ObjectStorage):
    def __init__(self) -> None:
        self.presigned_gets: list[tuple[str, int, str | None]] = []

    async def put_stream(
        self,
        key: str,
        data: StreamData,  # noqa: ARG002
        *,
        content_type: str,
        content_disposition: str | None = None,
    ) -> ObjectMetadata:
        return ObjectMetadata(
            key=key,
            size_bytes=1,
            content_type=content_type,
            content_disposition=content_disposition,
        )

    async def get_stream(
        self,
        key: str,
        *,
        chunk_size: int = DEFAULT_STREAM_CHUNK_SIZE,  # noqa: ARG002
    ) -> AsyncIterator[bytes]:
        if False:
            yield b""
        raise FileNotFoundError(key)

    async def get_bytes(self, key: str) -> bytes:
        raise FileNotFoundError(key)

    async def head(self, key: str) -> ObjectMetadata | None:  # noqa: ARG002
        return None

    async def delete(self, key: str) -> None:  # noqa: ARG002
        return None

    async def delete_prefix(self, prefix: str) -> int:  # noqa: ARG002
        return 0

    async def presign_put(
        self,
        key: str,
        *,
        content_type: str,
        content_disposition: str | None = None,
        expires_in: int,
    ) -> PresignedUpload:
        raise NotImplementedError

    async def presign_get(
        self,
        key: str,
        *,
        expires_in: int,
        content_type: str | None = None,
    ) -> PresignedDownload:
        self.presigned_gets.append((key, expires_in, content_type))
        return PresignedDownload(
            url=f"https://s3.example.test/bucket/{key}?X-Amz-Signature=deadbeef",
            expires_in=expires_in,
            content_type=content_type,
        )


async def _bootstrap_session(
    client: httpx.AsyncClient,
    *,
    auth_transport: str = "bearer",
) -> tuple[dict[str, str], UUID]:
    req_headers = {"Origin": "http://localhost:3000"} if auth_transport == "cookie" else None
    resp = await client.post("/api/v1/auth/session", headers=req_headers)
    assert resp.status_code == 200
    body = resp.json()
    session_id = UUID(body["session_id"])
    if auth_transport == "bearer":
        return {"Authorization": f"Bearer {body['session_token']}"}, session_id
    return {"Origin": "http://localhost:3000"}, session_id


async def _create_workspace(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    name: str = "Inspector Test WS",
) -> UUID:
    resp = await client.post("/api/v1/workspaces", headers=headers, json={"name": name})
    assert resp.status_code == 201
    return UUID(resp.json()["id"])


async def _seed_pdf_document_with_pages(  # noqa: PLR0913
    engine: AsyncEngine,
    storage: LocalObjectStorage,
    workspace_id: UUID,
    *,
    filename: str = "Policy_2025.pdf",
    doc_type: str = "digital",
    mime_type: str = "application/pdf",
    raw_bytes: bytes | None = None,
    with_crop: bool = True,
    with_render_asset: bool = False,
) -> tuple[UUID, UUID | None]:
    pdf_bytes = (
        raw_bytes
        if raw_bytes is not None
        else build_synthetic_pdf(
            [
                PageSpec(lines=(TextLineSpec(x=72, y=720, text="Page 1 content: BRPD-14."),)),
                PageSpec(lines=(TextLineSpec(x=72, y=720, text="Page 2 content: 50 lakh BDT."),)),
            ]
        )
    )
    doc_id = uuid4()
    orig_key = f"workspaces/{workspace_id}/documents/{doc_id}/original/{filename}"
    await storage.put_stream(
        orig_key,
        io.BytesIO(pdf_bytes),
        content_type=mime_type,
        content_disposition=f'inline; filename="{filename}"',
    )

    crop_id: UUID | None = None
    render_key: str | None = None
    if with_render_asset:
        png = _tiny_png_bytes()
        render_id = uuid4()
        render_key = f"workspaces/{workspace_id}/documents/{doc_id}/renders/page_1.png"
        await storage.put_stream(
            render_key,
            io.BytesIO(png),
            content_type="image/png",
            content_disposition='inline; filename="page_1.png"',
        )
    else:
        render_id = uuid4()

    session_factory = create_session_factory(engine)
    async with session_factory() as db, db.begin():
        db.add(
            Document(
                id=doc_id,
                workspace_id=workspace_id,
                filename=filename,
                sanitized_filename=filename,
                content_sha256=hashlib.sha256(pdf_bytes).hexdigest(),
                mime_type=mime_type,
                doc_type=doc_type,
                size_bytes=len(pdf_bytes),
                page_count=2 if doc_type in {"digital", "scanned", "mixed"} else 1,
                status="ready",
                document_year=2025,
                original_storage_key=orig_key,
            )
        )
        await db.flush()
        db.add(
            DocumentPage(
                id=uuid4(),
                workspace_id=workspace_id,
                document_id=doc_id,
                page_number=1,
                extraction_mode="digital" if doc_type == "digital" else "vision",
                triage_reason="clean_digital" if doc_type == "digital" else "scanned_image",
                status="ready",
                markdown_content="# Page 1 ONLY\n\nUn-stitched page 1 markdown.",
                ocr_confidence=0.92,
                low_ocr_confidence=False,
                has_tables=True,
                has_charts=with_crop,
                render_storage_key=render_key,
            )
        )
        if doc_type in {"digital", "scanned", "mixed"}:
            db.add(
                DocumentPage(
                    id=uuid4(),
                    workspace_id=workspace_id,
                    document_id=doc_id,
                    page_number=2,
                    extraction_mode="vision",
                    triage_reason="dense_table",
                    status="ready",
                    markdown_content="# Page 2 ONLY\n\nUn-stitched page 2 markdown.",
                    ocr_confidence=0.58,
                    low_ocr_confidence=True,
                    has_tables=True,
                    has_charts=False,
                )
            )
            # Multi-page stitched chunk distinct from un-stitched per-page Markdown.
            db.add(
                DocumentChunk(
                    id=uuid4(),
                    workspace_id=workspace_id,
                    document_id=doc_id,
                    chunk_index=0,
                    primary_page=1,
                    page_numbers=[1, 2],
                    table_group_id="tbl-1",
                    section_heading="Stitched Rate Table",
                    content="STITCHED_P1_PLUS_P2_CONTENT",
                    normalized_text="stitched_p1_plus_p2_content",
                    token_count=10,
                    low_ocr_confidence=True,
                    document_year=2025,
                )
            )
        if with_render_asset and render_key is not None:
            db.add(
                DocumentAsset(
                    id=render_id,
                    workspace_id=workspace_id,
                    document_id=doc_id,
                    page_number=1,
                    asset_type="page_render",
                    caption="Page 1 rendered image",
                    storage_key=render_key,
                    mime_type="image/png",
                    byte_size=len(_tiny_png_bytes()),
                )
            )
        if with_crop:
            crop_id = uuid4()
            crop_bytes = _tiny_png_bytes()
            crop_key = f"workspaces/{workspace_id}/documents/{doc_id}/assets/{crop_id}.png"
            await storage.put_stream(
                crop_key,
                io.BytesIO(crop_bytes),
                content_type="image/png",
                content_disposition=f'inline; filename="{crop_id}.png"',
            )
            db.add(
                DocumentAsset(
                    id=crop_id,
                    workspace_id=workspace_id,
                    document_id=doc_id,
                    page_number=1,
                    asset_type="chart_crop",
                    crop_bbox_json={"x_min": 0.1, "y_min": 0.2, "x_max": 0.8, "y_max": 0.7},
                    caption="Rate trend chart",
                    storage_key=crop_key,
                    mime_type="image/png",
                    byte_size=len(crop_bytes),
                )
            )
    return doc_id, crop_id


@pytest.mark.asyncio
async def test_inspector_pages_unstitched_markdown_inlined_urls_and_lazy_render_dedup(  # noqa: PLR0915
    db_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    db_url = resolve_test_database_url()
    settings = _make_settings(tmp_path, db_url)
    storage = LocalObjectStorage(tmp_path / "storage")
    app = create_app(settings, engine=db_engine, storage=storage, start_job_runner=False)

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
            follow_redirects=False,
        ) as client,
    ):
        headers_a, _ = await _bootstrap_session(client)
        headers_b, _ = await _bootstrap_session(client)
        ws_id = await _create_workspace(client, headers_a)
        doc_id, crop_id = await _seed_pdf_document_with_pages(
            db_engine, storage, ws_id, with_crop=True, with_render_asset=False
        )
        assert crop_id is not None

        # Page index
        idx_resp = await client.get(f"/api/v1/documents/{doc_id}/pages", headers=headers_a)
        assert idx_resp.status_code == 200
        idx_body = idx_resp.json()
        assert idx_body["page_count"] == 2
        assert [p["page_number"] for p in idx_body["items"]] == [1, 2]
        assert idx_body["items"][1]["low_ocr_confidence"] is True
        assert idx_body["items"][0]["has_charts"] is True

        # Cross-user denied with 404
        cross_idx = await client.get(f"/api/v1/documents/{doc_id}/pages", headers=headers_b)
        assert cross_idx.status_code == 404
        cross_orig = await client.get(f"/api/v1/documents/{doc_id}/original-url", headers=headers_b)
        assert cross_orig.status_code == 404
        cross_asset = await client.get(f"/api/v1/assets/{crop_id}/url", headers=headers_b)
        assert cross_asset.status_code == 404

        # Invalid page number -> 422; absent page -> 404
        bad_page = await client.get(f"/api/v1/documents/{doc_id}/pages/0", headers=headers_a)
        assert bad_page.status_code == 422
        missing_page = await client.get(f"/api/v1/documents/{doc_id}/pages/99", headers=headers_a)
        assert missing_page.status_code == 404

        # Spy on render_pdf_pages_async to verify semaphore acquisition & dedup caching
        render_calls = 0
        sem_locked_during_render: list[bool] = []
        sem = app.state.heavy_task_semaphore

        async def _spy_render(
            *_args: Any,
            output_dir: Path,
            semaphore: asyncio.Semaphore,
            **_kwargs: Any,
        ) -> list[PdfRenderedPage]:
            nonlocal render_calls
            async with semaphore:
                render_calls += 1
                sem_locked_during_render.append(semaphore.locked())
                await asyncio.sleep(0.05)
                out_file = output_dir / "page_1.webp"
                img = Image.new("RGB", (8, 8), color=(10, 20, 30))
                img.save(out_file, format="WEBP")
                return [
                    PdfRenderedPage(
                        page_number=1,
                        path=out_file,
                        width=8,
                        height=8,
                        byte_size=out_file.stat().st_size,
                        mime_type="image/webp",
                    )
                ]

        with patch("provena.api.v1.inspector.render_pdf_pages_async", _spy_render):
            r1, r2 = await asyncio.gather(
                client.get(f"/api/v1/documents/{doc_id}/pages/1", headers=headers_a),
                client.get(f"/api/v1/documents/{doc_id}/pages/1", headers=headers_a),
            )

        assert r1.status_code == 200
        assert r2.status_code == 200
        assert sem_locked_during_render
        assert all(sem_locked_during_render)
        assert not sem.locked()

        body = r1.json()
        # Un-stitched per-page markdown is distinct from stitched multi-page chunk
        assert "Un-stitched page 1 markdown." in body["markdown_content"]
        assert "STITCHED_P1_PLUS_P2_CONTENT" not in body["markdown_content"]
        assert body["page_render"] is not None
        assert body["page_render"]["url"].startswith("http://localhost:8000/api/v1/assets/")
        assert body["page_render"]["expires_in"] == 900
        assert body["page_render"]["content_type"] == "image/webp"
        assert len(body["assets"]) == 1
        assert body["assets"][0]["id"] == str(crop_id)
        assert body["assets"][0]["asset_type"] == "chart_crop"
        assert body["assets"][0]["url"].startswith(
            f"http://localhost:8000/api/v1/assets/{crop_id}?exp="
        )
        assert body["assets"][0]["expires_in"] == 900
        assert body["assets"][0]["content_type"] == "image/png"

        # Second request MUST hit cached page_render row with zero extra render call
        calls_before = render_calls
        with patch("provena.api.v1.inspector.render_pdf_pages_async", _spy_render):
            r3 = await client.get(f"/api/v1/documents/{doc_id}/pages/1", headers=headers_a)
        assert r3.status_code == 200
        assert render_calls == calls_before
        assert (
            r3.json()["page_render"]["url"].split("?")[0]
            == body["page_render"]["url"].split("?")[0]
        )

        # SELECT ... FOR UPDATE dedup guarantees strictly ONE page_render row
        sf = create_session_factory(db_engine)
        async with sf() as db:
            render_rows = (
                await db.scalars(
                    select(DocumentAsset).where(
                        DocumentAsset.document_id == doc_id,
                        DocumentAsset.page_number == 1,
                        DocumentAsset.asset_type == "page_render",
                    )
                )
            ).all()
        assert len(render_rows) == 1
        assert (
            render_rows[0].storage_key
            == f"workspaces/{ws_id}/documents/{doc_id}/renders/page_1.webp"
        )


@pytest.mark.asyncio
async def test_local_signed_urls_range_headers_replay_tamper_expiry_and_mime_guard(  # noqa: PLR0915
    db_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    db_url = resolve_test_database_url()
    settings = _make_settings(tmp_path, db_url)
    storage = LocalObjectStorage(tmp_path / "storage")
    app = create_app(settings, engine=db_engine, storage=storage, start_job_runner=False)
    signing_key = settings.ASSET_URL_SIGNING_KEY.get_secret_value()  # type: ignore[union-attr]

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
            follow_redirects=False,
        ) as client,
    ):
        headers_a, _ = await _bootstrap_session(client)
        ws_id = await _create_workspace(client, headers_a)
        doc_id, crop_id = await _seed_pdf_document_with_pages(
            db_engine, storage, ws_id, with_crop=True
        )
        assert crop_id is not None

        # Text doc for attachment Content-Disposition check
        md_bytes = b"# Notes\n\nSafe markdown attachment.\n"
        md_doc_id, _ = await _seed_pdf_document_with_pages(
            db_engine,
            storage,
            ws_id,
            filename="notes.md",
            doc_type="markdown",
            mime_type="text/plain; charset=utf-8",
            raw_bytes=md_bytes,
            with_crop=False,
        )

        # JSON URL-minting (zero 302 redirects)
        orig_mint = await client.get(f"/api/v1/documents/{doc_id}/original-url", headers=headers_a)
        assert orig_mint.status_code == 200
        assert "location" not in orig_mint.headers
        orig_url = orig_mint.json()["url"]
        assert orig_url.startswith(f"http://localhost:8000/api/v1/documents/{doc_id}/original?exp=")

        asset_mint = await client.get(f"/api/v1/assets/{crop_id}/url", headers=headers_a)
        assert asset_mint.status_code == 200
        assert "location" not in asset_mint.headers
        asset_url = asset_mint.json()["url"]

        # Valid Range: bytes=0-63 on PDF original
        orig_path = orig_url.removeprefix("http://localhost:8000")
        range_resp = await client.get(orig_path, headers={"Range": "bytes=0-63"})
        assert range_resp.status_code == 206
        assert len(range_resp.content) == 64
        assert range_resp.content.startswith(b"%PDF-")
        assert range_resp.headers["accept-ranges"] == "bytes"
        assert range_resp.headers["content-range"].startswith("bytes 0-63/")
        assert range_resp.headers["referrer-policy"] == "no-referrer"
        assert range_resp.headers["cache-control"] == "private"
        assert range_resp.headers["x-content-type-options"] == "nosniff"
        assert range_resp.headers["content-disposition"].startswith("inline;")
        assert range_resp.headers["content-type"] == "application/pdf"

        # MD attachment Content-Disposition & safe text/plain content type
        md_mint = await client.get(f"/api/v1/documents/{md_doc_id}/original-url", headers=headers_a)
        md_path = md_mint.json()["url"].removeprefix("http://localhost:8000")
        md_resp = await client.get(md_path)
        assert md_resp.status_code == 200
        assert md_resp.headers["content-disposition"].startswith("attachment;")
        assert md_resp.headers["content-type"].startswith("text/plain")

        # Cross-resource replay: original sig used on asset route -> 403
        exp, orig_sig = sign_resource_url_params(
            "original", doc_id, signing_key=signing_key, expires_in=900
        )
        replay_1 = await client.get(f"/api/v1/assets/{doc_id}?exp={exp}&sig={orig_sig}")
        assert replay_1.status_code == 403

        # Asset sig used on original route -> 403
        a_exp, a_sig = sign_resource_url_params(
            "asset", crop_id, signing_key=signing_key, expires_in=900
        )
        replay_2 = await client.get(f"/api/v1/documents/{crop_id}/original?exp={a_exp}&sig={a_sig}")
        assert replay_2.status_code == 403

        # Tampered sig & non-integer exp -> 403 (NOT 422!)
        bad_sig = ("0" if orig_sig[0] != "0" else "1") + orig_sig[1:]
        assert (
            await client.get(f"/api/v1/documents/{doc_id}/original?exp={exp}&sig={bad_sig}")
        ).status_code == 403
        assert (
            await client.get(f"/api/v1/documents/{doc_id}/original?exp=abc&sig={orig_sig}")
        ).status_code == 403

        # Missing or expired sig -> 401
        assert (await client.get(f"/api/v1/documents/{doc_id}/original")).status_code == 401
        expired_exp, expired_sig = sign_resource_url_params(
            "original",
            doc_id,
            signing_key=signing_key,
            expires_in=60,
            now=int(time.time()) - 120,
        )
        assert (
            await client.get(
                f"/api/v1/documents/{doc_id}/original?exp={expired_exp}&sig={expired_sig}"
            )
        ).status_code == 401

        # Strict image MIME allow-list blocks untrusted SVG/HTML on /assets/{id}
        svg_asset_id = uuid4()
        svg_key = f"workspaces/{ws_id}/documents/{doc_id}/assets/{svg_asset_id}.bin"
        await storage.put_stream(
            svg_key,
            io.BytesIO(b"<svg></svg>"),
            content_type="image/svg+xml",
        )
        sf = create_session_factory(db_engine)
        async with sf() as db, db.begin():
            db.add(
                DocumentAsset(
                    id=svg_asset_id,
                    workspace_id=ws_id,
                    document_id=doc_id,
                    page_number=1,
                    asset_type="diagram_crop",
                    caption="bad svg",
                    storage_key=svg_key,
                    mime_type="image/svg+xml",
                    byte_size=11,
                )
            )
        svg_mint = await client.get(f"/api/v1/assets/{svg_asset_id}/url", headers=headers_a)
        svg_path = svg_mint.json()["url"].removeprefix("http://localhost:8000")
        svg_resp = await client.get(svg_path)
        assert svg_resp.status_code == 200
        assert svg_resp.headers["content-type"] == "application/octet-stream"
        assert svg_resp.headers["x-content-type-options"] == "nosniff"

        # Deleted backing object returns 404 even with valid signature
        await storage.delete(svg_key)
        assert (await client.get(svg_path)).status_code == 404

        # Valid asset stream works with security headers
        asset_path = asset_url.removeprefix("http://localhost:8000")
        asset_resp = await client.get(asset_path)
        assert asset_resp.status_code == 200
        assert asset_resp.headers["content-type"] == "image/png"
        assert asset_resp.headers["referrer-policy"] == "no-referrer"
        assert asset_resp.headers["cache-control"] == "private"
        assert asset_resp.headers["x-content-type-options"] == "nosniff"


@pytest.mark.asyncio
async def test_s3_mode_mints_presigned_json_and_returns_404_on_local_signed_routes(
    db_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    db_url = resolve_test_database_url()
    settings = _make_settings(
        tmp_path,
        db_url,
        STORAGE_BACKEND="s3",
        UPLOAD_STRATEGY="presigned_s3",
        S3_ENDPOINT_URL="https://s3.example.test",
        S3_BUCKET="provena-test",
        S3_REGION="ap-southeast-1",
        S3_ACCESS_KEY_ID="test-ak",
        S3_SECRET_ACCESS_KEY="test-sk",  # noqa: S106
    )
    fake_s3 = _FakeS3Storage()
    local_tmp = LocalObjectStorage(tmp_path / "seed_only")
    app = create_app(settings, engine=db_engine, storage=fake_s3, start_job_runner=False)
    signing_key = settings.ASSET_URL_SIGNING_KEY.get_secret_value()  # type: ignore[union-attr]

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
            follow_redirects=False,
        ) as client,
    ):
        headers_a, _ = await _bootstrap_session(client)
        ws_id = await _create_workspace(client, headers_a, name="S3 WS")
        doc_id, crop_id = await _seed_pdf_document_with_pages(
            db_engine, local_tmp, ws_id, with_crop=True
        )
        assert crop_id is not None

        orig_mint = await client.get(f"/api/v1/documents/{doc_id}/original-url", headers=headers_a)
        assert orig_mint.status_code == 200
        assert "location" not in orig_mint.headers
        assert orig_mint.json()["url"].startswith("https://s3.example.test/bucket/")
        assert orig_mint.json()["expires_in"] == 900

        asset_mint = await client.get(f"/api/v1/assets/{crop_id}/url", headers=headers_a)
        assert asset_mint.status_code == 200
        assert asset_mint.json()["url"].startswith("https://s3.example.test/bucket/")

        # Local streaming routes MUST return 404 in s3 mode even with valid HMAC signature
        exp, orig_sig = sign_resource_url_params(
            "original", doc_id, signing_key=signing_key, expires_in=900
        )
        a_exp, a_sig = sign_resource_url_params(
            "asset", crop_id, signing_key=signing_key, expires_in=900
        )
        assert (
            await client.get(f"/api/v1/documents/{doc_id}/original?exp={exp}&sig={orig_sig}")
        ).status_code == 404
        assert (
            await client.get(f"/api/v1/assets/{crop_id}?exp={a_exp}&sig={a_sig}")
        ).status_code == 404


@pytest.mark.asyncio
async def test_chat_export_routes_isolation_csrf_streaming_guard_and_pdf_fallback(  # noqa: PLR0915
    db_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    db_url = resolve_test_database_url()
    settings = _make_settings(tmp_path, db_url)
    storage = LocalObjectStorage(tmp_path / "storage")
    app = create_app(settings, engine=db_engine, storage=storage, start_job_runner=False)
    planted_secret = "planted-export-secret-55443322"  # noqa: S105

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client,
    ):
        headers_a, session_a = await _bootstrap_session(client)
        headers_b, _ = await _bootstrap_session(client)
        ws_id = await _create_workspace(client, headers_a, name="Export WS")
        doc_id, _ = await _seed_pdf_document_with_pages(db_engine, storage, ws_id, with_crop=False)

        sf = create_session_factory(db_engine)
        conv_id = uuid4()
        empty_conv_id = uuid4()
        user_msg_id = uuid4()
        assistant_msg_id = uuid4()
        streaming_msg_id = uuid4()
        stopped_msg_id = uuid4()

        async with sf() as db, db.begin():
            db.add(
                Conversation(
                    id=conv_id,
                    workspace_id=ws_id,
                    owner_session_id=session_a,
                    title="Export Thread",
                )
            )
            db.add(
                Conversation(
                    id=empty_conv_id,
                    workspace_id=ws_id,
                    owner_session_id=session_a,
                    title="Empty Thread",
                )
            )
            await db.flush()
            db.add(
                Message(
                    id=user_msg_id,
                    conversation_id=conv_id,
                    role="user",
                    content_markdown="What is the BRPD-14 rule?",
                    status="complete",
                )
            )
            db.add(
                Message(
                    id=assistant_msg_id,
                    conversation_id=conv_id,
                    role="assistant",
                    content_markdown=f"Limit is 50 lakh BDT [[c1]]. Secret: {planted_secret}",
                    status="complete",
                    confidence="high",
                    cross_checked_doc_count=1,
                    pipeline_mode="provena",
                    provider_id="gemini",
                    model_id="test-model",
                    latency_ms=420,
                    input_tokens=100,
                    output_tokens=20,
                )
            )
            db.add(
                Message(
                    id=streaming_msg_id,
                    conversation_id=conv_id,
                    role="assistant",
                    content_markdown="Still streaming...",
                    status="streaming",
                )
            )
            db.add(
                Message(
                    id=stopped_msg_id,
                    conversation_id=conv_id,
                    role="assistant",
                    content_markdown="Partial stopped answer.",
                    status="stopped",
                )
            )
            await db.flush()
            db.add(
                MessageCitation(
                    id=uuid4(),
                    message_id=assistant_msg_id,
                    citation_key="c1",
                    document_id=doc_id,
                    document_filename="Policy_2025.pdf",
                    primary_page=1,
                    page_numbers=[1, 2],
                    section_heading="SME",
                    excerpt="BRPD-14 sets 50 lakh BDT.",
                    low_ocr_confidence=True,
                    verified=True,
                )
            )

        # Cross-user access denied with 404
        assert (
            await client.post(
                f"/api/v1/messages/{assistant_msg_id}/export",
                headers=headers_b,
                json={"format": "markdown"},
            )
        ).status_code == 404
        assert (
            await client.post(
                f"/api/v1/conversations/{conv_id}/export",
                headers=headers_b,
                json={"format": "markdown"},
            )
        ).status_code == 404

        # Streaming message rejected with 422; stopped message allowed with 200
        stream_resp = await client.post(
            f"/api/v1/messages/{streaming_msg_id}/export",
            headers=headers_a,
            json={"format": "markdown"},
        )
        assert stream_resp.status_code == 422
        assert stream_resp.json()["code"] == "VALIDATION_ERROR"

        stopped_resp = await client.post(
            f"/api/v1/messages/{stopped_msg_id}/export",
            headers=headers_a,
            json={"format": "markdown"},
        )
        assert stopped_resp.status_code == 200

        # Single-answer Markdown export includes bibliography & strips secret
        with registered_secret(planted_secret):
            md_resp = await client.post(
                f"/api/v1/messages/{assistant_msg_id}/export",
                headers=headers_a,
                json={"format": "markdown"},
            )
        assert md_resp.status_code == 200
        assert md_resp.headers["content-type"].startswith("text/markdown")
        assert md_resp.headers["content-disposition"].startswith("attachment;")
        assert md_resp.headers["x-content-type-options"] == "nosniff"
        assert md_resp.headers["cache-control"] == "private"
        md_text = md_resp.text
        assert planted_secret not in md_text
        assert "[REDACTED]" in md_text
        assert "Policy_2025.pdf" in md_text
        assert "2025" in md_text
        assert "digital, vision" in md_text
        assert "Low OCR" in md_text
        assert "What is the BRPD-14 rule?" in md_text

        # Empty conversation export succeeds cleanly
        empty_resp = await client.post(
            f"/api/v1/conversations/{empty_conv_id}/export",
            headers=headers_a,
            json={"format": "markdown"},
        )
        assert empty_resp.status_code == 200
        assert "No messages in this conversation yet." in empty_resp.text

        # PDF success path
        async def _fake_pdf_ok(*_args: Any, **_kwargs: Any) -> bytes:
            return b"%PDF-1.7\n%mock\n%%EOF\n"

        with patch("provena.api.v1.chat.export_conversation_pdf", _fake_pdf_ok):
            pdf_ok = await client.post(
                f"/api/v1/conversations/{conv_id}/export",
                headers=headers_a,
                json={"format": "pdf"},
            )
        assert pdf_ok.status_code == 200
        assert pdf_ok.headers["content-type"] == "application/pdf"
        assert pdf_ok.content.startswith(b"%PDF-")

        # PDF fallback path -> 503 EXPORT_PDF_FALLBACK_REQUIRED
        async def _fake_pdf_timeout(*_args: Any, **_kwargs: Any) -> bytes:
            raise ExportPdfFallbackRequiredError(
                details={"fallback_format": "markdown", "reason": "timeout"}
            )

        with patch("provena.api.v1.chat.export_conversation_pdf", _fake_pdf_timeout):
            pdf_fail = await client.post(
                f"/api/v1/messages/{assistant_msg_id}/export",
                headers=headers_a,
                json={"format": "pdf"},
            )
        assert pdf_fail.status_code == 503
        assert pdf_fail.json()["code"] == "EXPORT_PDF_FALLBACK_REQUIRED"
        assert pdf_fail.json()["details"]["fallback_format"] == "markdown"


@pytest.mark.asyncio
async def test_export_cookie_mode_csrf_rejected(
    db_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    db_url = resolve_test_database_url()
    settings = _make_settings(tmp_path, db_url, AUTH_TRANSPORT="cookie")
    storage = LocalObjectStorage(tmp_path / "storage")
    app = create_app(settings, engine=db_engine, storage=storage, start_job_runner=False)

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client,
    ):
        headers, _ = await _bootstrap_session(client, auth_transport="cookie")
        # Missing / wrong Origin on export POSTs rejected with 403
        r1 = await client.post(
            f"/api/v1/messages/{uuid4()}/export",
            headers={"Origin": "https://evil.example"},
            json={"format": "markdown"},
        )
        r2 = await client.post(
            f"/api/v1/conversations/{uuid4()}/export",
            json={"format": "markdown"},
        )
        assert r1.status_code == 403
        assert r2.status_code == 403
        # Matching Origin proceeds past CSRF (404 missing conversation)
        r3 = await client.post(
            f"/api/v1/conversations/{uuid4()}/export",
            headers=headers,
            json={"format": "markdown"},
        )
        assert r3.status_code == 404
