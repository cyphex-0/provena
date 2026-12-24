from __future__ import annotations

import asyncio
import io
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any
from urllib.parse import quote
from uuid import UUID, uuid4

import structlog
from fastapi import APIRouter, Query
from fastapi import Path as FastApiPath
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import select

from provena.api.deps import (
    DbSessionDep,
    HeavyTaskSemaphoreDep,
    PrincipalDep,
    SessionFactoryDep,
    SettingsDep,
    StorageDep,
)
from provena.auth.dependencies import get_workspace_for_read
from provena.core.errors import NotFoundError
from provena.core.logging import redact_text
from provena.core.security import (
    SignedResourceType,
    build_signed_resource_url,
    verify_resource_url_signature,
)
from provena.db.models.document import Document, DocumentAsset, DocumentPage
from provena.ingestion.pdf_worker import PdfWorkerError, render_pdf_pages_async
from provena.ingestion.validation import (
    STREAM_CHUNK_SIZE,
    build_safe_object_headers,
    get_extension,
)
from provena.storage.base import validate_storage_key
from provena.storage.local import LocalObjectStorage

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from provena.auth.service import Principal
    from provena.core.config import Settings
    from provena.storage.base import ObjectStorage

logger = structlog.get_logger("provena.api.inspector")

router = APIRouter(tags=["inspector"])

_PDF_DOC_TYPES: frozenset[str] = frozenset({"digital", "scanned", "mixed"})
_SAFE_ASSET_MIME_TYPES: frozenset[str] = frozenset({"image/png", "image/jpeg", "image/webp"})
_EXT_TO_IMAGE_MIME: dict[str, str] = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}
_EXT_BY_IMAGE_MIME: dict[str, str] = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/webp": ".webp",
}
_LAZY_RENDER_TIMEOUT_SECONDS = 45.0


class MintedUrlResponse(BaseModel):
    url: str
    expires_in: int
    content_type: str


class PageIndexItem(BaseModel):
    page_number: int
    extraction_mode: str | None
    triage_reason: str | None
    status: str
    low_ocr_confidence: bool
    has_tables: bool
    has_charts: bool
    last_error: str | None = None


class PageIndexResponse(BaseModel):
    document_id: UUID
    page_count: int
    items: list[PageIndexItem]


class PageAssetItem(BaseModel):
    id: UUID
    asset_type: str
    caption: str | None
    crop_bbox_json: dict[str, Any] | None = None
    url: str
    expires_in: int
    content_type: str


class PageDetailResponse(BaseModel):
    document_id: UUID
    page_number: int
    extraction_mode: str | None
    triage_reason: str | None
    status: str
    markdown_content: str
    ocr_confidence: float | None
    low_ocr_confidence: bool
    has_tables: bool
    has_charts: bool
    page_render: MintedUrlResponse | None
    assets: list[PageAssetItem]


def _safe_asset_mime_and_disposition(
    *,
    mime_type: str | None,
    storage_key: str,
    asset_id: UUID,
) -> tuple[str, str]:
    normalized = (mime_type or "").split(";", maxsplit=1)[0].strip().lower()
    if normalized in _SAFE_ASSET_MIME_TYPES:
        safe_mime = normalized
    else:
        ext = get_extension(storage_key)
        safe_mime = _EXT_TO_IMAGE_MIME.get(ext, "application/octet-stream")

    safe_ext = _EXT_BY_IMAGE_MIME.get(safe_mime, ".bin")
    safe_name = f"asset-{asset_id}{safe_ext}"
    disposition = f"inline; filename=\"{safe_name}\"; filename*=UTF-8''{quote(safe_name, safe='')}"
    return safe_mime, disposition


def _build_signed_file_response(
    file_path: Path,
    *,
    content_type: str,
    content_disposition: str,
) -> FileResponse:
    return FileResponse(
        path=file_path,
        media_type=content_type,
        filename=None,
        headers={
            "Referrer-Policy": "no-referrer",
            "Cache-Control": "private",
            "X-Content-Type-Options": "nosniff",
            "Content-Disposition": content_disposition,
        },
    )


async def _load_document_for_read(
    db: AsyncSession,
    document_id: UUID,
    principal: Principal,
) -> Document:
    doc = await db.get(Document, document_id)
    if doc is None:
        msg = "Document not found."
        raise NotFoundError(msg)
    await get_workspace_for_read(doc.workspace_id, principal, db)
    return doc


async def _load_asset_for_read(
    db: AsyncSession,
    asset_id: UUID,
    principal: Principal,
) -> DocumentAsset:
    asset = await db.get(DocumentAsset, asset_id)
    if asset is None:
        msg = "Asset not found."
        raise NotFoundError(msg)
    await get_workspace_for_read(asset.workspace_id, principal, db)
    return asset


async def _mint_download_url(  # noqa: PLR0913
    storage: ObjectStorage,
    settings: Settings,
    *,
    resource_type: SignedResourceType,
    resource_id: UUID,
    storage_key: str,
    content_type: str,
) -> MintedUrlResponse:
    ttl = settings.PRESIGN_EXPIRES_SECONDS
    if settings.STORAGE_BACKEND == "s3":
        presigned = await storage.presign_get(
            storage_key,
            expires_in=ttl,
            content_type=content_type,
        )
        return MintedUrlResponse(
            url=presigned.url,
            expires_in=presigned.expires_in,
            content_type=presigned.content_type or content_type,
        )

    if settings.ASSET_URL_SIGNING_KEY is None:
        msg = "Signed URL service is unavailable."
        raise NotFoundError(msg)
    url = build_signed_resource_url(
        resource_type,
        resource_id,
        backend_origin=settings.PUBLIC_BACKEND_ORIGIN,
        signing_key=settings.ASSET_URL_SIGNING_KEY.get_secret_value(),
        expires_in=ttl,
    )
    return MintedUrlResponse(url=url, expires_in=ttl, content_type=content_type)


def _require_local_signed_streaming(
    settings: Settings,
    storage: ObjectStorage,
) -> tuple[LocalObjectStorage, str]:
    if (
        settings.STORAGE_BACKEND != "local"
        or not isinstance(storage, LocalObjectStorage)
        or settings.ASSET_URL_SIGNING_KEY is None
    ):
        msg = "Resource not found."
        raise NotFoundError(msg)
    return storage, settings.ASSET_URL_SIGNING_KEY.get_secret_value()


async def _download_storage_to_path(
    storage: ObjectStorage,
    storage_key: str,
    dest_path: Path,
) -> None:
    handle = await asyncio.to_thread(dest_path.open, "wb")
    try:
        async for chunk in storage.get_stream(storage_key, chunk_size=STREAM_CHUNK_SIZE):
            await asyncio.to_thread(handle.write, chunk)
    finally:
        await asyncio.to_thread(handle.close)


async def _upsert_page_render_asset_locked(  # noqa: PLR0913
    session_factory: async_sessionmaker[AsyncSession],
    *,
    workspace_id: UUID,
    document_id: UUID,
    page_id: UUID,
    page_number: int,
    storage_key: str,
    mime_type: str,
    byte_size: int,
) -> tuple[UUID, str, str]:
    """Insert a page_render DocumentAsset safely under SELECT ... FOR UPDATE on DocumentPage."""
    async with session_factory() as tx, tx.begin():
        locked_page = await tx.scalar(
            select(DocumentPage).where(DocumentPage.id == page_id).with_for_update()
        )
        existing = await tx.scalar(
            select(DocumentAsset)
            .where(
                DocumentAsset.document_id == document_id,
                DocumentAsset.page_number == page_number,
                DocumentAsset.asset_type == "page_render",
            )
            .order_by(DocumentAsset.created_at.asc(), DocumentAsset.id.asc())
            .limit(1)
        )
        if existing is not None:
            safe_mime, _ = _safe_asset_mime_and_disposition(
                mime_type=existing.mime_type,
                storage_key=existing.storage_key,
                asset_id=existing.id,
            )
            if locked_page is not None and locked_page.render_storage_key is None:
                locked_page.render_storage_key = existing.storage_key
            return existing.id, existing.storage_key, safe_mime

        asset_id = uuid4()
        tx.add(
            DocumentAsset(
                id=asset_id,
                workspace_id=workspace_id,
                document_id=document_id,
                page_number=page_number,
                asset_type="page_render",
                crop_bbox_json=None,
                caption=f"Page {page_number} rendered image",
                storage_key=storage_key,
                mime_type=mime_type,
                byte_size=byte_size,
            )
        )
        if locked_page is not None:
            locked_page.render_storage_key = storage_key
        return asset_id, storage_key, mime_type


async def _ensure_lazy_page_render(  # noqa: PLR0913
    *,
    session_factory: async_sessionmaker[AsyncSession],
    storage: ObjectStorage,
    settings: Settings,
    heavy_task_semaphore: asyncio.Semaphore,
    workspace_id: UUID,
    document_id: UUID,
    page_id: UUID,
    page_number: int,
    original_storage_key: str,
    existing_render_key: str | None,
) -> tuple[UUID, str, str] | None:
    """Backfill or lazily render page_render WebP under shared heavy_task_semaphore."""
    if existing_render_key is not None:
        meta = await storage.head(existing_render_key)
        if meta is not None:
            ext = get_extension(existing_render_key)
            mime_type = _EXT_TO_IMAGE_MIME.get(ext, "image/webp")
            return await _upsert_page_render_asset_locked(
                session_factory,
                workspace_id=workspace_id,
                document_id=document_id,
                page_id=page_id,
                page_number=page_number,
                storage_key=existing_render_key,
                mime_type=mime_type,
                byte_size=meta.size_bytes,
            )

    render_key = validate_storage_key(
        f"workspaces/{workspace_id}/documents/{document_id}/renders/page_{page_number}.webp"
    )
    try:
        with tempfile.TemporaryDirectory(prefix="provena-render-") as tmp_dir:
            tmp_root = Path(tmp_dir)
            pdf_path = tmp_root / "source.pdf"
            out_dir = tmp_root / "out"
            await asyncio.to_thread(out_dir.mkdir, parents=True, exist_ok=True)
            await _download_storage_to_path(storage, original_storage_key, pdf_path)

            rendered = await render_pdf_pages_async(
                pdf_path,
                pages=[page_number],
                output_dir=out_dir,
                semaphore=heavy_task_semaphore,
                max_dim_px=settings.VISION_MAX_IMAGE_DIM_PX,
                image_format="webp",
                isolation_mode=settings.PDF_ISOLATION_MODE,
                timeout_seconds=_LAZY_RENDER_TIMEOUT_SECONDS,
            )
            if not rendered:
                return None
            render_bytes = await asyncio.to_thread(rendered[0].path.read_bytes)
    except (FileNotFoundError, PdfWorkerError, TimeoutError, OSError) as exc:
        logger.warning(
            "lazy_page_render_failed",
            document_id=str(document_id),
            page_number=page_number,
            error=redact_text(str(exc))[:300],
        )
        return None

    await storage.put_stream(
        render_key,
        io.BytesIO(render_bytes),
        content_type="image/webp",
        content_disposition=f'inline; filename="page_{page_number}.webp"',
    )
    return await _upsert_page_render_asset_locked(
        session_factory,
        workspace_id=workspace_id,
        document_id=document_id,
        page_id=page_id,
        page_number=page_number,
        storage_key=render_key,
        mime_type="image/webp",
        byte_size=len(render_bytes),
    )


@router.get("/documents/{document_id}/pages", response_model=PageIndexResponse)
async def list_document_pages(
    document_id: UUID,
    db: DbSessionDep,
    principal: PrincipalDep,
) -> PageIndexResponse:
    """Return ordered per-page metadata index for a readable document."""
    doc = await _load_document_for_read(db, document_id, principal)
    rows = (
        await db.scalars(
            select(DocumentPage)
            .where(DocumentPage.document_id == doc.id)
            .order_by(DocumentPage.page_number.asc())
        )
    ).all()
    return PageIndexResponse(
        document_id=doc.id,
        page_count=doc.page_count,
        items=[
            PageIndexItem(
                page_number=row.page_number,
                extraction_mode=row.extraction_mode,
                triage_reason=row.triage_reason,
                status=row.status,
                low_ocr_confidence=row.low_ocr_confidence,
                has_tables=row.has_tables,
                has_charts=row.has_charts,
                last_error=redact_text(row.last_error) if row.last_error else None,
            )
            for row in rows
        ],
    )


async def _resolve_page_render_url(  # noqa: PLR0913
    *,
    render_asset_info: tuple[UUID, str, str] | None,
    doc_type: str,
    doc_filename: str,
    workspace_id: UUID,
    document_id: UUID,
    page_id: UUID,
    page_number: int,
    original_storage_key: str,
    existing_render_key: str | None,
    session_factory: async_sessionmaker[AsyncSession],
    storage: ObjectStorage,
    settings: Settings,
    heavy_task_semaphore: asyncio.Semaphore,
) -> MintedUrlResponse | None:
    if render_asset_info is not None:
        r_id, r_key, r_mime = render_asset_info
        return await _mint_download_url(
            storage,
            settings,
            resource_type="asset",
            resource_id=r_id,
            storage_key=r_key,
            content_type=r_mime,
        )
    if doc_type in _PDF_DOC_TYPES:
        lazy_info = await _ensure_lazy_page_render(
            session_factory=session_factory,
            storage=storage,
            settings=settings,
            heavy_task_semaphore=heavy_task_semaphore,
            workspace_id=workspace_id,
            document_id=document_id,
            page_id=page_id,
            page_number=page_number,
            original_storage_key=original_storage_key,
            existing_render_key=existing_render_key,
        )
        if lazy_info is None:
            return None
        r_id, r_key, r_mime = lazy_info
        return await _mint_download_url(
            storage,
            settings,
            resource_type="asset",
            resource_id=r_id,
            storage_key=r_key,
            content_type=r_mime,
        )
    if doc_type == "image":
        safe_orig_headers = build_safe_object_headers(doc_filename, doc_type)
        return await _mint_download_url(
            storage,
            settings,
            resource_type="original",
            resource_id=document_id,
            storage_key=original_storage_key,
            content_type=safe_orig_headers["Content-Type"],
        )
    return None


@router.get("/documents/{document_id}/pages/{page_number}", response_model=PageDetailResponse)
async def get_document_page_detail(  # noqa: PLR0913, PLR0917
    document_id: UUID,
    page_number: Annotated[int, FastApiPath(ge=1)],
    db: DbSessionDep,
    session_factory: SessionFactoryDep,
    principal: PrincipalDep,
    settings: SettingsDep,
    storage: StorageDep,
    heavy_task_semaphore: HeavyTaskSemaphoreDep,
) -> PageDetailResponse:
    """Return un-stitched page Markdown, OCR flag, and inlined pre-minted asset/render URLs."""
    doc = await _load_document_for_read(db, document_id, principal)
    page = await db.scalar(
        select(DocumentPage).where(
            DocumentPage.document_id == doc.id,
            DocumentPage.page_number == page_number,
        )
    )
    if page is None:
        msg = "Document page not found."
        raise NotFoundError(msg)

    assets = (
        await db.scalars(
            select(DocumentAsset)
            .where(
                DocumentAsset.document_id == doc.id,
                DocumentAsset.page_number == page_number,
            )
            .order_by(DocumentAsset.created_at.asc(), DocumentAsset.id.asc())
        )
    ).all()

    # Snapshot all scalar attributes strictly before releasing the DB read transaction.
    ws_id = doc.workspace_id
    doc_id = doc.id
    doc_type = doc.doc_type
    doc_filename = doc.sanitized_filename
    original_storage_key = doc.original_storage_key
    page_id = page.id
    page_extraction_mode = page.extraction_mode
    page_triage_reason = page.triage_reason
    page_status = page.status
    page_markdown = page.markdown_content
    page_ocr_confidence = page.ocr_confidence
    page_low_ocr = page.low_ocr_confidence
    page_has_tables = page.has_tables
    page_has_charts = page.has_charts
    existing_render_key = page.render_storage_key

    render_asset_info: tuple[UUID, str, str] | None = None
    crop_snapshots: list[tuple[UUID, str, str | None, dict[str, Any] | None, str, str]] = []
    for asset in assets:
        safe_mime, _ = _safe_asset_mime_and_disposition(
            mime_type=asset.mime_type,
            storage_key=asset.storage_key,
            asset_id=asset.id,
        )
        if asset.asset_type == "page_render":
            if render_asset_info is None:
                render_asset_info = (asset.id, asset.storage_key, safe_mime)
        else:
            crop_snapshots.append(
                (
                    asset.id,
                    asset.asset_type,
                    asset.caption,
                    asset.crop_bbox_json,
                    asset.storage_key,
                    safe_mime,
                )
            )

    if db.in_transaction():
        # Release DB read transaction strictly before storage IO, semaphore, or pdf_worker calls.
        await db.rollback()

    page_render = await _resolve_page_render_url(
        render_asset_info=render_asset_info,
        doc_type=doc_type,
        doc_filename=doc_filename,
        workspace_id=ws_id,
        document_id=doc_id,
        page_id=page_id,
        page_number=page_number,
        original_storage_key=original_storage_key,
        existing_render_key=existing_render_key,
        session_factory=session_factory,
        storage=storage,
        settings=settings,
        heavy_task_semaphore=heavy_task_semaphore,
    )

    asset_items: list[PageAssetItem] = []
    for a_id, a_type, a_caption, a_bbox, a_key, a_mime in crop_snapshots:
        minted = await _mint_download_url(
            storage,
            settings,
            resource_type="asset",
            resource_id=a_id,
            storage_key=a_key,
            content_type=a_mime,
        )
        asset_items.append(
            PageAssetItem(
                id=a_id,
                asset_type=a_type,
                caption=a_caption,
                crop_bbox_json=a_bbox,
                url=minted.url,
                expires_in=minted.expires_in,
                content_type=minted.content_type,
            )
        )

    return PageDetailResponse(
        document_id=doc_id,
        page_number=page_number,
        extraction_mode=page_extraction_mode,
        triage_reason=page_triage_reason,
        status=page_status,
        markdown_content=page_markdown,
        ocr_confidence=page_ocr_confidence,
        low_ocr_confidence=page_low_ocr,
        has_tables=page_has_tables,
        has_charts=page_has_charts,
        page_render=page_render,
        assets=asset_items,
    )


@router.get("/documents/{document_id}/original-url", response_model=MintedUrlResponse)
async def mint_document_original_url(
    document_id: UUID,
    db: DbSessionDep,
    principal: PrincipalDep,
    settings: SettingsDep,
    storage: StorageDep,
) -> MintedUrlResponse:
    """Mint a short-lived JSON download URL for the original file (zero 302 redirects)."""
    doc = await _load_document_for_read(db, document_id, principal)
    safe_headers = build_safe_object_headers(doc.sanitized_filename, doc.doc_type)
    orig_key = doc.original_storage_key
    doc_id = doc.id
    if db.in_transaction():
        await db.rollback()
    return await _mint_download_url(
        storage,
        settings,
        resource_type="original",
        resource_id=doc_id,
        storage_key=orig_key,
        content_type=safe_headers["Content-Type"],
    )


@router.get("/assets/{asset_id}/url", response_model=MintedUrlResponse)
async def mint_asset_url(
    asset_id: UUID,
    db: DbSessionDep,
    principal: PrincipalDep,
    settings: SettingsDep,
    storage: StorageDep,
) -> MintedUrlResponse:
    """Mint a short-lived JSON URL for a page render or visual crop (zero 302 redirects)."""
    asset = await _load_asset_for_read(db, asset_id, principal)
    safe_mime, _ = _safe_asset_mime_and_disposition(
        mime_type=asset.mime_type,
        storage_key=asset.storage_key,
        asset_id=asset.id,
    )
    a_id = asset.id
    a_key = asset.storage_key
    if db.in_transaction():
        await db.rollback()
    return await _mint_download_url(
        storage,
        settings,
        resource_type="asset",
        resource_id=a_id,
        storage_key=a_key,
        content_type=safe_mime,
    )


@router.get("/documents/{document_id}/original")
async def stream_local_document_original(  # noqa: PLR0913, PLR0917
    document_id: UUID,
    db: DbSessionDep,
    settings: SettingsDep,
    storage: StorageDep,
    exp: Annotated[str | None, Query()] = None,
    sig: Annotated[str | None, Query()] = None,
) -> FileResponse:
    """Stream original document bytes in local mode using resource-bound HMAC + HTTP Range."""
    local_storage, signing_key = _require_local_signed_streaming(settings, storage)
    verify_resource_url_signature(
        "original",
        document_id,
        exp=exp,
        sig=sig,
        signing_key=signing_key,
    )
    doc = await db.get(Document, document_id)
    if doc is None:
        msg = "Document not found."
        raise NotFoundError(msg)
    orig_key = doc.original_storage_key
    safe_headers = build_safe_object_headers(doc.sanitized_filename, doc.doc_type)
    if db.in_transaction():
        await db.rollback()

    try:
        file_path = await local_storage.resolve_existing_path(orig_key)
    except (FileNotFoundError, ValueError) as exc:
        msg = "Document file not found."
        raise NotFoundError(msg) from exc

    return _build_signed_file_response(
        file_path,
        content_type=safe_headers["Content-Type"],
        content_disposition=safe_headers["Content-Disposition"],
    )


@router.get("/assets/{asset_id}")
async def stream_local_asset(  # noqa: PLR0913, PLR0917
    asset_id: UUID,
    db: DbSessionDep,
    settings: SettingsDep,
    storage: StorageDep,
    exp: Annotated[str | None, Query()] = None,
    sig: Annotated[str | None, Query()] = None,
) -> FileResponse:
    """Stream asset bytes in local mode using resource-bound HMAC + HTTP Range."""
    local_storage, signing_key = _require_local_signed_streaming(settings, storage)
    verify_resource_url_signature(
        "asset",
        asset_id,
        exp=exp,
        sig=sig,
        signing_key=signing_key,
    )
    asset = await db.get(DocumentAsset, asset_id)
    if asset is None:
        msg = "Asset not found."
        raise NotFoundError(msg)
    a_key = asset.storage_key
    safe_mime, disposition = _safe_asset_mime_and_disposition(
        mime_type=asset.mime_type,
        storage_key=a_key,
        asset_id=asset.id,
    )
    if db.in_transaction():
        await db.rollback()

    try:
        file_path = await local_storage.resolve_existing_path(a_key)
    except (FileNotFoundError, ValueError) as exc:
        msg = "Asset file not found."
        raise NotFoundError(msg) from exc

    return _build_signed_file_response(
        file_path,
        content_type=safe_mime,
        content_disposition=disposition,
    )
