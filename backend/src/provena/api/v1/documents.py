from __future__ import annotations

import asyncio
import contextlib
import re
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING, Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, File, Form, Query, UploadFile
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, func, select

from provena.api.deps import (
    CsrfCheckDep,
    DbSessionDep,
    HeavyTaskSemaphoreDep,
    PrincipalDep,
    SettingsDep,
    StorageDep,
)
from provena.auth.dependencies import (
    get_workspace_for_mutation,
    get_workspace_for_read,
)
from provena.core.errors import (
    DuplicateSkippedError,
    NotFoundError,
    ProvenaValidationError,
    UnsupportedFileTypeError,
    VersionConflictError,
)
from provena.db.models.document import (
    DOC_TYPES,
    DOCUMENT_STATUSES,
    Document,
    DocumentPage,
    DocumentRelation,
)
from provena.db.models.ops import BackgroundJob
from provena.ingestion.validation import (
    ACTIVE_DOCUMENT_EXCLUDED_STATUSES,
    MAX_HEADER_SNIFF_BYTES,
    STREAM_CHUNK_SIZE,
    build_safe_object_headers,
    check_duplicate_or_conflict,
    probe_pdf_integrity,
    sanitize_filename,
    stream_to_temp_file,
    validate_batch_count,
    validate_extension,
    validate_extension_and_magic_bytes,
    validate_size_limit,
)
from provena.storage.base import validate_storage_key

if TYPE_CHECKING:
    from collections.abc import AsyncIterator
    from pathlib import Path

    from sqlalchemy.ext.asyncio import AsyncSession

    from provena.storage.base import ObjectMetadata, ObjectStorage

router = APIRouter(tags=["documents"])

ResolutionMode = Literal["keep_separate", "supersede"]
SortKey = Literal[
    "created_at",
    "filename",
    "document_date",
    "status",
    "page_count",
    "created_at_asc",
    "created_at_desc",
    "filename_asc",
    "filename_desc",
    "document_date_asc",
    "document_date_desc",
    "status_asc",
    "status_desc",
    "page_count_asc",
    "page_count_desc",
]
SortDir = Literal["asc", "desc"]
BulkAction = Literal["add_tag", "delete_selected"]

_MAX_TAG_LEN = 64
_SHA256_HEX_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f]")


class DocumentItem(BaseModel):
    id: UUID
    workspace_id: UUID
    filename: str
    sanitized_filename: str
    content_sha256: str
    mime_type: str
    doc_type: str
    size_bytes: int
    page_count: int
    status: str
    tags: list[str]
    document_date: date | None
    document_year: int | None
    date_source: str
    version_label: str | None
    version_group_id: UUID | None
    supersedes_document_ids: list[UUID] = Field(default_factory=list)
    has_low_ocr_pages: bool = False
    ready_pages: int = 0
    failed_pages: int = 0
    pending_vision_pages: int = 0
    error_code: str | None = None
    error_message: str | None = None
    created_at: datetime
    updated_at: datetime


class DocumentFacets(BaseModel):
    status: dict[str, int]
    doc_type: dict[str, int]
    tags: dict[str, int]


class DocumentListResponse(BaseModel):
    items: list[DocumentItem]
    total: int
    page: int
    page_size: int
    has_more: bool
    facets: DocumentFacets


class PreflightFileRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    filename: str = Field(min_length=1, max_length=255)
    content_type: str | None = Field(default=None, max_length=128)
    size_bytes: int = Field(gt=0)
    content_sha256: str | None = Field(default=None, min_length=64, max_length=64)


class PreflightRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    files: list[PreflightFileRequest] = Field(min_length=1)


class PreflightFileResult(BaseModel):
    filename: str
    sanitized_filename: str
    status: Literal["ok", "duplicate_skip", "version_conflict", "rejected"]
    matched_document_id: UUID | None = None
    matched_filename: str | None = None
    error_code: str | None = None
    error_message: str | None = None


class PreflightResponse(BaseModel):
    max_upload_size_mb: int
    max_files_per_batch: int
    results: list[PreflightFileResult]


class UploadUrlRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    filename: str = Field(min_length=1, max_length=255)
    content_type: str | None = Field(default=None, max_length=128)
    size_bytes: int = Field(gt=0)
    content_sha256: str | None = Field(default=None, min_length=64, max_length=64)
    resolution: ResolutionMode | None = None
    matched_document_id: UUID | None = None


class UploadUrlResponse(BaseModel):
    upload_url: str
    storage_key: str
    expires_in: int
    headers: dict[str, str]


class CommitUploadRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    storage_key: str = Field(min_length=1, max_length=512)
    filename: str = Field(min_length=1, max_length=255)
    size_bytes: int | None = Field(default=None, gt=0)
    content_sha256: str | None = Field(default=None, min_length=64, max_length=64)
    resolution: ResolutionMode | None = None
    matched_document_id: UUID | None = None
    tags: list[str] = Field(default_factory=list)


class DocumentUploadResponse(BaseModel):
    document: DocumentItem
    job_id: UUID


class DocumentPatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tags: list[str] | None = None
    document_date: date | None = None
    document_year: int | None = Field(default=None, ge=1900, le=2200)
    supersedes_document_ids: list[UUID] | None = None


class DocumentDeleteResponse(BaseModel):
    deleted: bool
    document_id: UUID


class BulkDocumentsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: BulkAction
    document_ids: list[UUID] = Field(min_length=1)
    tag: str | None = Field(default=None, max_length=_MAX_TAG_LEN)


class BulkDocumentsResponse(BaseModel):
    action: BulkAction
    affected_count: int
    document_ids: list[UUID]


def _escape_ilike(raw: str) -> str:
    return raw.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _normalize_sha256(raw: str | None) -> str | None:
    if raw is None:
        return None
    cleaned = raw.strip()
    if not _SHA256_HEX_RE.match(cleaned):
        msg = "content_sha256 must be a 64-character hexadecimal SHA-256 digest."
        raise ProvenaValidationError(msg)
    return cleaned.lower()


def _normalize_tags(raw_tags: list[str]) -> list[str]:
    cleaned: list[str] = []
    seen: set[str] = set()
    for tag in raw_tags:
        t = _CONTROL_CHAR_RE.sub("", tag).strip()
        if not t or len(t) > _MAX_TAG_LEN:
            continue
        lower = t.lower()
        if lower not in seen:
            seen.add(lower)
            cleaned.append(t)
    return cleaned


def _parse_sort(sort: SortKey, order: SortDir) -> tuple[str, SortDir]:
    if sort.endswith("_asc"):
        return sort[:-4], "asc"
    if sort.endswith("_desc"):
        return sort[:-5], "desc"
    return sort, order


def _to_document_item(
    doc: Document,
    *,
    supersedes_ids: list[UUID] | None = None,
    page_stats: tuple[bool, int, int, int] = (False, 0, 0, 0),
) -> DocumentItem:
    has_low_ocr, ready_pages, failed_pages, pending_vision = page_stats
    return DocumentItem(
        id=doc.id,
        workspace_id=doc.workspace_id,
        filename=doc.filename,
        sanitized_filename=doc.sanitized_filename,
        content_sha256=doc.content_sha256,
        mime_type=doc.mime_type,
        doc_type=doc.doc_type,
        size_bytes=doc.size_bytes,
        page_count=doc.page_count,
        status=doc.status,
        tags=list(doc.tags),
        document_date=doc.document_date,
        document_year=doc.document_year,
        date_source=doc.date_source,
        version_label=doc.version_label,
        version_group_id=doc.version_group_id,
        supersedes_document_ids=supersedes_ids or [],
        has_low_ocr_pages=has_low_ocr,
        ready_pages=ready_pages,
        failed_pages=failed_pages,
        pending_vision_pages=pending_vision,
        error_code=doc.error_code,
        error_message=doc.error_message,
        created_at=doc.created_at,
        updated_at=doc.updated_at,
    )


async def _iter_upload_file(upload_file: UploadFile) -> AsyncIterator[bytes]:
    while True:
        chunk = await upload_file.read(STREAM_CHUNK_SIZE)
        if not chunk:
            break
        yield chunk


async def _iter_temp_file(path: Path) -> AsyncIterator[bytes]:
    handle = await asyncio.to_thread(path.open, "rb")
    try:
        while True:
            chunk = await asyncio.to_thread(handle.read, STREAM_CHUNK_SIZE)
            if not chunk:
                break
            yield chunk
    finally:
        await asyncio.to_thread(handle.close)


async def _safe_delete_object(storage: ObjectStorage, key: str) -> None:
    with contextlib.suppress(Exception):
        await storage.delete(key)


async def _load_supersedes_map(
    db: AsyncSession,
    document_ids: list[UUID],
) -> dict[UUID, list[UUID]]:
    if not document_ids:
        return {}
    rows = (
        await db.execute(
            select(DocumentRelation.source_document_id, DocumentRelation.target_document_id).where(
                DocumentRelation.source_document_id.in_(document_ids),
                DocumentRelation.relation_type == "supersedes",
            )
        )
    ).all()
    mapping: dict[UUID, list[UUID]] = {}
    for src, tgt in rows:
        mapping.setdefault(src, []).append(tgt)
    return mapping


async def _load_page_stats_map(
    db: AsyncSession,
    document_ids: list[UUID],
) -> dict[UUID, tuple[bool, int, int, int]]:
    if not document_ids:
        return {}
    rows = (
        await db.execute(
            select(
                DocumentPage.document_id,
                func.bool_or(DocumentPage.low_ocr_confidence),
                func.count(DocumentPage.id).filter(DocumentPage.status == "ready"),
                func.count(DocumentPage.id).filter(DocumentPage.status == "failed"),
                func.count(DocumentPage.id).filter(DocumentPage.status == "pending_vision_limit"),
            )
            .where(DocumentPage.document_id.in_(document_ids))
            .group_by(DocumentPage.document_id)
        )
    ).all()
    return {
        doc_id: (bool(low_ocr), int(ready or 0), int(failed or 0), int(pending or 0))
        for doc_id, low_ocr, ready, failed, pending in rows
    }


async def _resolve_supersedes_target(
    db: AsyncSession,
    *,
    workspace_id: UUID,
    requested_target_id: UUID | None,
    detected_target_id: UUID | None,
) -> UUID:
    target_id = requested_target_id or detected_target_id
    if target_id is None:
        msg = "matched_document_id is required when resolution='supersede'."
        raise ProvenaValidationError(msg)
    found = (
        await db.execute(
            select(Document.id).where(
                Document.id == target_id,
                Document.workspace_id == workspace_id,
                Document.status.notin_(ACTIVE_DOCUMENT_EXCLUDED_STATUSES),
            )
        )
    ).scalar_one_or_none()
    if found is None:
        msg = "matched_document_id does not reference an active document in this workspace."
        raise ProvenaValidationError(msg)
    return found


def _verify_stored_object_headers(meta: ObjectMetadata, expected_headers: dict[str, str]) -> None:
    expected_ct = expected_headers["Content-Type"].strip().lower()
    if meta.content_type is None or meta.content_type.strip().lower() != expected_ct:
        msg = "Uploaded object Content-Type metadata does not match required safe header."
        raise ProvenaValidationError(msg)

    expected_mode = (
        expected_headers["Content-Disposition"].split(";", maxsplit=1)[0].strip().lower()
    )
    if meta.content_disposition is None:
        msg = "Uploaded object is missing required Content-Disposition metadata."
        raise ProvenaValidationError(msg)
    actual_mode = meta.content_disposition.split(";", maxsplit=1)[0].strip().lower()
    if actual_mode != expected_mode:
        msg = "Uploaded object Content-Disposition metadata does not match required safe policy."
        raise ProvenaValidationError(msg)


async def _create_document_and_job(  # noqa: PLR0913
    db: AsyncSession,
    *,
    workspace_id: UUID,
    document_id: UUID,
    filename: str,
    sanitized: str,
    content_sha256: str,
    mime_type: str,
    doc_type: str,
    size_bytes: int,
    page_count: int,
    storage_key: str,
    tags: list[str],
    supersedes_target_id: UUID | None,
) -> tuple[Document, BackgroundJob]:
    now = datetime.now(UTC)
    doc = Document(
        id=document_id,
        workspace_id=workspace_id,
        filename=filename,
        sanitized_filename=sanitized,
        content_sha256=content_sha256,
        mime_type=mime_type,
        doc_type=doc_type,
        size_bytes=size_bytes,
        page_count=page_count,
        status="queued",
        tags=tags,
        date_source="auto",
        original_storage_key=storage_key,
        created_at=now,
        updated_at=now,
    )
    job = BackgroundJob(
        id=uuid4(),
        job_type="ingest_document",
        workspace_id=workspace_id,
        target_id=document_id,
        payload_json={"document_id": str(document_id), "storage_key": storage_key},
        status="queued",
        created_at=now,
        updated_at=now,
    )
    if db.in_transaction():
        await db.rollback()
    async with db.begin():
        db.add(doc)
        db.add(job)
        if supersedes_target_id is not None and supersedes_target_id != document_id:
            db.add(
                DocumentRelation(
                    id=uuid4(),
                    workspace_id=workspace_id,
                    source_document_id=document_id,
                    target_document_id=supersedes_target_id,
                    relation_type="supersedes",
                    created_by="user",
                )
            )
    return doc, job


@router.get("/workspaces/{workspace_id}/documents", response_model=DocumentListResponse)
async def list_documents(  # noqa: PLR0913, PLR0917
    workspace_id: UUID,
    db: DbSessionDep,
    principal: PrincipalDep,
    q: Annotated[str | None, Query(max_length=200)] = None,
    status: Annotated[str | None, Query(max_length=40)] = None,
    doc_type: Annotated[str | None, Query(max_length=40)] = None,
    tag: Annotated[str | None, Query(max_length=64)] = None,
    sort: SortKey = "created_at_desc",
    order: SortDir = "desc",
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> DocumentListResponse:
    await get_workspace_for_read(workspace_id, principal, db)

    if status is not None and status not in DOCUMENT_STATUSES:
        msg = f"Invalid status filter: '{status}'."
        raise ProvenaValidationError(msg)
    if doc_type is not None and doc_type not in DOC_TYPES:
        msg = f"Invalid doc_type filter: '{doc_type}'."
        raise ProvenaValidationError(msg)

    filters = [Document.workspace_id == workspace_id]
    if q and q.strip():
        escaped = _escape_ilike(q.strip())
        filters.append(Document.filename.ilike(f"%{escaped}%", escape="\\"))
    if status:
        filters.append(Document.status == status)
    if doc_type:
        filters.append(Document.doc_type == doc_type)
    if tag and tag.strip():
        filters.append(Document.tags.contains([tag.strip()]))

    total = int(
        (await db.execute(select(func.count(Document.id)).where(*filters))).scalar_one() or 0
    )

    sort_field, effective_order = _parse_sort(sort, order)
    sort_col = {
        "created_at": Document.created_at,
        "filename": Document.filename,
        "document_date": Document.document_date,
        "status": Document.status,
        "page_count": Document.page_count,
    }[sort_field]
    sort_expr = sort_col.asc() if effective_order == "asc" else sort_col.desc()

    rows = (
        (
            await db.execute(
                select(Document)
                .where(*filters)
                .order_by(sort_expr, Document.id.desc())
                .offset((page - 1) * page_size)
                .limit(page_size)
            )
        )
        .scalars()
        .all()
    )
    doc_ids = [d.id for d in rows]
    supersedes_map = await _load_supersedes_map(db, doc_ids)
    page_stats_map = await _load_page_stats_map(db, doc_ids)

    # Workspace-wide facets for filter chips (contract keys: status, doc_type, tags).
    all_ws_docs = (
        await db.execute(
            select(Document.status, Document.doc_type, Document.tags).where(
                Document.workspace_id == workspace_id
            )
        )
    ).all()
    facet_status: dict[str, int] = {}
    facet_doc_type: dict[str, int] = {}
    facet_tags: dict[str, int] = {}
    for st, dt, tgs in all_ws_docs:
        facet_status[st] = facet_status.get(st, 0) + 1
        facet_doc_type[dt] = facet_doc_type.get(dt, 0) + 1
        for t in tgs or []:
            facet_tags[t] = facet_tags.get(t, 0) + 1

    return DocumentListResponse(
        items=[
            _to_document_item(
                d,
                supersedes_ids=supersedes_map.get(d.id, []),
                page_stats=page_stats_map.get(d.id, (False, 0, 0, 0)),
            )
            for d in rows
        ],
        total=total,
        page=page,
        page_size=page_size,
        has_more=(page * page_size) < total,
        facets=DocumentFacets(status=facet_status, doc_type=facet_doc_type, tags=facet_tags),
    )


@router.post("/workspaces/{workspace_id}/documents/preflight", response_model=PreflightResponse)
async def preflight_documents(
    workspace_id: UUID,
    payload: PreflightRequest,
    db: DbSessionDep,
    settings: SettingsDep,
    principal: PrincipalDep,
    _csrf: CsrfCheckDep,
) -> PreflightResponse:
    await get_workspace_for_mutation(workspace_id, principal, db)
    validate_batch_count(len(payload.files), max_files_per_batch=settings.MAX_FILES_PER_BATCH)

    results: list[PreflightFileResult] = []
    for item in payload.files:
        sanitized = sanitize_filename(item.filename)
        validate_extension(sanitized)
        validate_size_limit(item.size_bytes, max_upload_size_mb=settings.MAX_UPLOAD_SIZE_MB)
        normalized_sha = _normalize_sha256(item.content_sha256)
        check = await check_duplicate_or_conflict(
            db,
            workspace_id=workspace_id,
            sanitized_filename=sanitized,
            content_sha256=normalized_sha,
        )
        results.append(
            PreflightFileResult(
                filename=item.filename,
                sanitized_filename=sanitized,
                status=check.status,
                matched_document_id=check.matched_document_id,
                matched_filename=check.matched_filename,
            )
        )
    return PreflightResponse(
        max_upload_size_mb=settings.MAX_UPLOAD_SIZE_MB,
        max_files_per_batch=settings.MAX_FILES_PER_BATCH,
        results=results,
    )


@router.post("/workspaces/{workspace_id}/documents/upload-url", response_model=UploadUrlResponse)
async def create_upload_url(  # noqa: PLR0913, PLR0917
    workspace_id: UUID,
    payload: UploadUrlRequest,
    db: DbSessionDep,
    settings: SettingsDep,
    storage: StorageDep,
    principal: PrincipalDep,
    _csrf: CsrfCheckDep,
) -> UploadUrlResponse:
    if settings.UPLOAD_STRATEGY != "presigned_s3":
        msg = "Presigned upload URLs are only available when UPLOAD_STRATEGY='presigned_s3'."
        raise ProvenaValidationError(msg, details={"upload_strategy": settings.UPLOAD_STRATEGY})

    await get_workspace_for_mutation(workspace_id, principal, db)
    sanitized = sanitize_filename(payload.filename)
    doc_type, _ = validate_extension(sanitized)
    validate_size_limit(payload.size_bytes, max_upload_size_mb=settings.MAX_UPLOAD_SIZE_MB)
    normalized_sha = _normalize_sha256(payload.content_sha256)

    if normalized_sha is not None:
        dedup = await check_duplicate_or_conflict(
            db,
            workspace_id=workspace_id,
            sanitized_filename=sanitized,
            content_sha256=normalized_sha,
        )
        if dedup.status == "duplicate_skip":
            raise DuplicateSkippedError(
                details={
                    "matched_document_id": (
                        str(dedup.matched_document_id) if dedup.matched_document_id else None
                    )
                }
            )
        if dedup.status == "version_conflict" and payload.resolution is None:
            raise VersionConflictError(
                details={
                    "matched_document_id": (
                        str(dedup.matched_document_id) if dedup.matched_document_id else None
                    ),
                    "matched_filename": dedup.matched_filename,
                }
            )
        if dedup.status == "version_conflict" and payload.resolution == "supersede":
            await _resolve_supersedes_target(
                db,
                workspace_id=workspace_id,
                requested_target_id=payload.matched_document_id,
                detected_target_id=dedup.matched_document_id,
            )

    safe_headers = build_safe_object_headers(sanitized, doc_type)
    doc_id = uuid4()
    storage_key = f"workspaces/{workspace_id}/documents/{doc_id}/{sanitized}"

    if db.in_transaction():
        await db.rollback()

    presigned = await storage.presign_put(
        storage_key,
        content_type=safe_headers["Content-Type"],
        content_disposition=safe_headers["Content-Disposition"],
        expires_in=settings.PRESIGN_EXPIRES_SECONDS,
    )
    return UploadUrlResponse(
        upload_url=presigned.url,
        storage_key=presigned.storage_key,
        expires_in=presigned.expires_in,
        headers=presigned.headers,
    )


@router.post(
    "/workspaces/{workspace_id}/documents/commit-upload",
    response_model=DocumentUploadResponse,
    status_code=202,
)
async def commit_upload(  # noqa: C901, PLR0912, PLR0913, PLR0915, PLR0917
    workspace_id: UUID,
    payload: CommitUploadRequest,
    db: DbSessionDep,
    settings: SettingsDep,
    storage: StorageDep,
    principal: PrincipalDep,
    heavy_sem: HeavyTaskSemaphoreDep,
    _csrf: CsrfCheckDep,
) -> DocumentUploadResponse:
    if settings.UPLOAD_STRATEGY != "presigned_s3":
        msg = "commit-upload is only available when UPLOAD_STRATEGY='presigned_s3'."
        raise ProvenaValidationError(msg, details={"upload_strategy": settings.UPLOAD_STRATEGY})

    await get_workspace_for_mutation(workspace_id, principal, db)

    try:
        clean_key = validate_storage_key(payload.storage_key)
    except ValueError as exc:
        raise ProvenaValidationError(str(exc)) from exc

    expected_prefix = f"workspaces/{workspace_id}/documents/"
    if not clean_key.startswith(expected_prefix):
        msg = "storage_key does not belong to this workspace."
        raise ProvenaValidationError(msg)

    existing_key = (
        await db.execute(
            select(Document.id).where(Document.original_storage_key == clean_key).limit(1)
        )
    ).scalar_one_or_none()
    if existing_key is not None:
        msg = "storage_key is already committed to an existing document."
        raise ProvenaValidationError(msg)

    if db.in_transaction():
        await db.rollback()

    sanitized = sanitize_filename(payload.filename)
    declared_doc_type, _ = validate_extension(sanitized)
    expected_sha = _normalize_sha256(payload.content_sha256)
    expected_headers = build_safe_object_headers(sanitized, declared_doc_type)

    meta = await storage.head(clean_key)
    if meta is None:
        msg = "Uploaded object not found in storage."
        raise NotFoundError(msg)

    tmp_path: Path | None = None
    try:
        if meta.size_bytes <= 0:
            msg = "Uploaded object is empty."
            raise UnsupportedFileTypeError(msg)  # noqa: TRY301
        validate_size_limit(meta.size_bytes, max_upload_size_mb=settings.MAX_UPLOAD_SIZE_MB)
        if payload.size_bytes is not None and meta.size_bytes != payload.size_bytes:
            msg = "Uploaded object size does not match declared size_bytes."
            raise ProvenaValidationError(msg)  # noqa: TRY301
        _verify_stored_object_headers(meta, expected_headers)

        tmp_path, size_bytes, content_sha256, header_bytes = await stream_to_temp_file(
            storage.get_stream(clean_key, chunk_size=STREAM_CHUNK_SIZE),
            max_upload_size_mb=settings.MAX_UPLOAD_SIZE_MB,
        )
        if expected_sha is not None and content_sha256 != expected_sha:
            msg = "Uploaded object SHA-256 digest does not match declared content_sha256."
            raise ProvenaValidationError(msg)  # noqa: TRY301

        is_truncated = size_bytes > MAX_HEADER_SNIFF_BYTES
        doc_type, safe_mime = validate_extension_and_magic_bytes(
            sanitized, header_bytes, is_truncated=is_truncated
        )

        page_count = 0
        if doc_type == "digital":
            page_count = await probe_pdf_integrity(
                tmp_path,
                semaphore=heavy_sem,
                isolation_mode=settings.PDF_ISOLATION_MODE,
                max_total_pages=settings.MAX_TOTAL_PAGES_PER_DOC,
            )

        dedup = await check_duplicate_or_conflict(
            db,
            workspace_id=workspace_id,
            sanitized_filename=sanitized,
            content_sha256=content_sha256,
        )
        supersedes_target_id: UUID | None = None
        if dedup.status == "version_conflict" and payload.resolution == "supersede":
            supersedes_target_id = await _resolve_supersedes_target(
                db,
                workspace_id=workspace_id,
                requested_target_id=payload.matched_document_id,
                detected_target_id=dedup.matched_document_id,
            )
        if db.in_transaction():
            await db.rollback()

        if dedup.status == "duplicate_skip":
            raise DuplicateSkippedError(  # noqa: TRY301
                details={
                    "matched_document_id": (
                        str(dedup.matched_document_id) if dedup.matched_document_id else None
                    )
                }
            )
        if dedup.status == "version_conflict" and payload.resolution is None:
            raise VersionConflictError(  # noqa: TRY301
                details={
                    "matched_document_id": (
                        str(dedup.matched_document_id) if dedup.matched_document_id else None
                    ),
                    "matched_filename": dedup.matched_filename,
                }
            )

        doc_id = uuid4()
        doc, job = await _create_document_and_job(
            db,
            workspace_id=workspace_id,
            document_id=doc_id,
            filename=payload.filename,
            sanitized=sanitized,
            content_sha256=content_sha256,
            mime_type=safe_mime,
            doc_type=doc_type,
            size_bytes=size_bytes,
            page_count=page_count,
            storage_key=clean_key,
            tags=_normalize_tags(payload.tags),
            supersedes_target_id=supersedes_target_id,
        )
    except BaseException:
        if db.in_transaction():
            await db.rollback()
        await _safe_delete_object(storage, clean_key)
        raise
    finally:
        if tmp_path is not None:
            await asyncio.to_thread(tmp_path.unlink, missing_ok=True)

    return DocumentUploadResponse(
        document=_to_document_item(
            doc, supersedes_ids=[supersedes_target_id] if supersedes_target_id else []
        ),
        job_id=job.id,
    )


@router.post(
    "/workspaces/{workspace_id}/documents/upload",
    response_model=DocumentUploadResponse,
    status_code=202,
)
async def upload_document_direct(  # noqa: C901, PLR0913, PLR0917
    workspace_id: UUID,
    db: DbSessionDep,
    settings: SettingsDep,
    storage: StorageDep,
    principal: PrincipalDep,
    heavy_sem: HeavyTaskSemaphoreDep,
    _csrf: CsrfCheckDep,
    file: Annotated[UploadFile, File()],
    resolution: Annotated[ResolutionMode | None, Form()] = None,
    matched_document_id: Annotated[UUID | None, Form()] = None,
    tags: Annotated[list[str] | None, Form()] = None,
) -> DocumentUploadResponse:
    if settings.UPLOAD_STRATEGY != "direct_backend":
        msg = "Direct multipart upload is only available when UPLOAD_STRATEGY='direct_backend'."
        raise ProvenaValidationError(msg, details={"upload_strategy": settings.UPLOAD_STRATEGY})

    await get_workspace_for_mutation(workspace_id, principal, db)
    if db.in_transaction():
        await db.rollback()

    raw_filename = file.filename or ""
    sanitized = sanitize_filename(raw_filename)
    validate_extension(sanitized)

    tmp_path: Path | None = None
    stored_key: str | None = None
    try:
        tmp_path, size_bytes, content_sha256, header_bytes = await stream_to_temp_file(
            _iter_upload_file(file),
            max_upload_size_mb=settings.MAX_UPLOAD_SIZE_MB,
        )
        is_truncated = size_bytes > MAX_HEADER_SNIFF_BYTES
        doc_type, safe_mime = validate_extension_and_magic_bytes(
            sanitized,
            header_bytes[:MAX_HEADER_SNIFF_BYTES],
            is_truncated=is_truncated,
        )

        page_count = 0
        if doc_type == "digital":
            page_count = await probe_pdf_integrity(
                tmp_path,
                semaphore=heavy_sem,
                isolation_mode=settings.PDF_ISOLATION_MODE,
                max_total_pages=settings.MAX_TOTAL_PAGES_PER_DOC,
            )

        dedup = await check_duplicate_or_conflict(
            db,
            workspace_id=workspace_id,
            sanitized_filename=sanitized,
            content_sha256=content_sha256,
        )
        supersedes_target_id: UUID | None = None
        if dedup.status == "version_conflict" and resolution == "supersede":
            supersedes_target_id = await _resolve_supersedes_target(
                db,
                workspace_id=workspace_id,
                requested_target_id=matched_document_id,
                detected_target_id=dedup.matched_document_id,
            )
        # Release the read transaction before streaming bytes into ObjectStorage.
        if db.in_transaction():
            await db.rollback()

        if dedup.status == "duplicate_skip":
            raise DuplicateSkippedError(  # noqa: TRY301
                details={
                    "matched_document_id": (
                        str(dedup.matched_document_id) if dedup.matched_document_id else None
                    )
                }
            )
        if dedup.status == "version_conflict" and resolution is None:
            raise VersionConflictError(  # noqa: TRY301
                details={
                    "matched_document_id": (
                        str(dedup.matched_document_id) if dedup.matched_document_id else None
                    ),
                    "matched_filename": dedup.matched_filename,
                }
            )

        doc_id = uuid4()
        stored_key = f"workspaces/{workspace_id}/documents/{doc_id}/{sanitized}"
        safe_headers = build_safe_object_headers(sanitized, doc_type)
        await storage.put_stream(
            stored_key,
            _iter_temp_file(tmp_path),
            content_type=safe_headers["Content-Type"],
            content_disposition=safe_headers["Content-Disposition"],
        )

        doc, job = await _create_document_and_job(
            db,
            workspace_id=workspace_id,
            document_id=doc_id,
            filename=raw_filename,
            sanitized=sanitized,
            content_sha256=content_sha256,
            mime_type=safe_mime,
            doc_type=doc_type,
            size_bytes=size_bytes,
            page_count=page_count,
            storage_key=stored_key,
            tags=_normalize_tags(tags or []),
            supersedes_target_id=supersedes_target_id,
        )
    except BaseException:
        if db.in_transaction():
            await db.rollback()
        if stored_key is not None:
            await _safe_delete_object(storage, stored_key)
        raise
    finally:
        await file.close()
        if tmp_path is not None:
            await asyncio.to_thread(tmp_path.unlink, missing_ok=True)

    return DocumentUploadResponse(
        document=_to_document_item(
            doc, supersedes_ids=[supersedes_target_id] if supersedes_target_id else []
        ),
        job_id=job.id,
    )


@router.patch("/documents/{document_id}", response_model=DocumentItem)
async def patch_document(  # noqa: C901
    document_id: UUID,
    payload: DocumentPatchRequest,
    db: DbSessionDep,
    principal: PrincipalDep,
    _csrf: CsrfCheckDep,
) -> DocumentItem:
    doc = (
        await db.execute(select(Document).where(Document.id == document_id))
    ).scalar_one_or_none()
    if doc is None:
        msg = "Document not found."
        raise NotFoundError(msg)

    await get_workspace_for_mutation(doc.workspace_id, principal, db)

    if payload.supersedes_document_ids is not None:
        if document_id in payload.supersedes_document_ids:
            msg = "A document cannot supersede itself."
            raise ProvenaValidationError(msg)
        if payload.supersedes_document_ids:
            found_ids = set(
                (
                    await db.execute(
                        select(Document.id).where(
                            Document.workspace_id == doc.workspace_id,
                            Document.id.in_(payload.supersedes_document_ids),
                        )
                    )
                )
                .scalars()
                .all()
            )
            missing = set(payload.supersedes_document_ids) - found_ids
            if missing:
                msg = "All supersedes_document_ids must belong to the same workspace."
                raise ProvenaValidationError(msg)

    changed = False
    if "tags" in payload.model_fields_set and payload.tags is not None:
        doc.tags = _normalize_tags(payload.tags)
        changed = True
    if "document_date" in payload.model_fields_set:
        doc.document_date = payload.document_date
        if payload.document_date is not None and "document_year" not in payload.model_fields_set:
            doc.document_year = payload.document_date.year
        doc.date_source = "user"
        changed = True
    if "document_year" in payload.model_fields_set:
        doc.document_year = payload.document_year
        doc.date_source = "user"
        changed = True
    if changed:
        doc.updated_at = datetime.now(UTC)

    if payload.supersedes_document_ids is not None:
        await db.execute(
            delete(DocumentRelation).where(
                DocumentRelation.source_document_id == document_id,
                DocumentRelation.relation_type == "supersedes",
            )
        )
        for target_id in dict.fromkeys(payload.supersedes_document_ids):
            db.add(
                DocumentRelation(
                    id=uuid4(),
                    workspace_id=doc.workspace_id,
                    source_document_id=document_id,
                    target_document_id=target_id,
                    relation_type="supersedes",
                    created_by="user",
                )
            )

    await db.commit()
    await db.refresh(doc)
    supersedes_map = await _load_supersedes_map(db, [doc.id])
    page_stats_map = await _load_page_stats_map(db, [doc.id])
    return _to_document_item(
        doc,
        supersedes_ids=supersedes_map.get(doc.id, []),
        page_stats=page_stats_map.get(doc.id, (False, 0, 0, 0)),
    )


@router.delete("/documents/{document_id}", response_model=DocumentDeleteResponse)
async def delete_document(
    document_id: UUID,
    db: DbSessionDep,
    storage: StorageDep,
    principal: PrincipalDep,
    _csrf: CsrfCheckDep,
) -> DocumentDeleteResponse:
    doc = (
        await db.execute(select(Document).where(Document.id == document_id))
    ).scalar_one_or_none()
    if doc is None:
        msg = "Document not found."
        raise NotFoundError(msg)

    await get_workspace_for_mutation(doc.workspace_id, principal, db)
    target_id = doc.id
    orig_key = doc.original_storage_key
    ws_id = doc.workspace_id
    if db.in_transaction():
        await db.rollback()

    await storage.delete(orig_key)
    await storage.delete_prefix(f"workspaces/{ws_id}/documents/{target_id}/")

    async with db.begin():
        await db.execute(
            delete(Document).where(Document.id == target_id, Document.workspace_id == ws_id)
        )

    return DocumentDeleteResponse(deleted=True, document_id=target_id)


@router.post("/workspaces/{workspace_id}/documents/bulk", response_model=BulkDocumentsResponse)
async def bulk_documents_action(
    workspace_id: UUID,
    payload: BulkDocumentsRequest,
    db: DbSessionDep,
    storage: StorageDep,
    principal: PrincipalDep,
    _csrf: CsrfCheckDep,
) -> BulkDocumentsResponse:
    await get_workspace_for_mutation(workspace_id, principal, db)
    unique_ids = list(dict.fromkeys(payload.document_ids))

    target_docs = list(
        (
            await db.execute(
                select(Document).where(
                    Document.workspace_id == workspace_id,
                    Document.id.in_(unique_ids),
                )
            )
        )
        .scalars()
        .all()
    )

    if payload.action == "add_tag":
        cleaned_tag = _CONTROL_CHAR_RE.sub("", payload.tag or "").strip()
        if not cleaned_tag:
            msg = "A non-empty tag is required for add_tag."
            raise ProvenaValidationError(msg)
        for doc in target_docs:
            existing_lower = {t.lower() for t in doc.tags}
            if cleaned_tag.lower() not in existing_lower:
                doc.tags = [*doc.tags, cleaned_tag]
                doc.updated_at = datetime.now(UTC)
        affected_ids = [doc.id for doc in target_docs]
        await db.commit()
        return BulkDocumentsResponse(
            action="add_tag",
            affected_count=len(affected_ids),
            document_ids=affected_ids,
        )

    # delete_selected: capture keys before rollback, delete storage first, then cascade DB rows.
    delete_targets = [(doc.id, doc.original_storage_key, doc.workspace_id) for doc in target_docs]
    if db.in_transaction():
        await db.rollback()
    for doc_id, orig_key, ws_id in delete_targets:
        await storage.delete(orig_key)
        await storage.delete_prefix(f"workspaces/{ws_id}/documents/{doc_id}/")

    target_ids = [doc_id for doc_id, _, _ in delete_targets]
    if target_ids:
        async with db.begin():
            await db.execute(
                delete(Document).where(
                    Document.workspace_id == workspace_id,
                    Document.id.in_(target_ids),
                )
            )
    return BulkDocumentsResponse(
        action="delete_selected",
        affected_count=len(target_ids),
        document_ids=target_ids,
    )
