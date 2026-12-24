from __future__ import annotations

import asyncio
import hashlib
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal
from uuid import UUID, uuid4

import structlog
from pgvector import HalfVector
from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from provena.core.config import MAX_HALFVEC_HNSW_DIMS, EmbeddingProfileConfig
from provena.core.errors import NotFoundError, ProvenaValidationError
from provena.db.models.document import (
    ChunkEmbedding,
    Document,
    DocumentChunk,
    DocumentPage,
)
from provena.db.models.ops import BackgroundJob
from provena.db.models.provider import RoutingConfig
from provena.db.models.workspace import EmbeddingProfile, Workspace
from provena.ingestion.chunker import (
    ChunkDraft,
    chunk_document,
    extract_gfm_tables_from_markdown,
    format_embedding_text,
)
from provena.ingestion.cleanup import (
    CleanedPage,
    PageCleanupInput,
    StitchedTableBlock,
    cleanup_document_pages,
    extract_document_date,
)
from provena.ingestion.digital_parser import (
    ParsedTable,
    parse_csv_file,
    parse_digital_pdf_pages,
    parse_text_file,
)
from provena.ingestion.pdf_worker import inspect_pdf_batched, probe_pdf_async
from provena.ingestion.triage import (
    TriageConfig,
    TriageReason,
    classify_document_type,
    escalate_dense_table_to_vision,
    triage_pages,
)
from provena.ingestion.validation import STREAM_CHUNK_SIZE
from provena.ingestion.vision_parser import (
    VisionPageInput,
    VisionPageResult,
    parse_vision_pages,
)
from provena.jobs.handlers import JobExecutionContext, resolve_job_owner_principal
from provena.providers.adapters.base import MAX_EMBED_BATCH_SIZE, EmbeddingRequest

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Mapping, Sequence

    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from provena.auth.service import Principal
    from provena.core.config import Settings
    from provena.jobs.repository import (
        ContinueVisionPayload,
        IngestDocumentPayload,
        ReindexWorkspacePayload,
    )
    from provena.providers.catalog import CatalogService
    from provena.storage.base import ObjectStorage

logger = structlog.get_logger("provena.ingestion.pipeline")

_MIN_EMBED_BATCH_SIZE = 16
_PDF_INSPECT_BATCH_SIZE = 10
_DIGITAL_PARSE_BATCH_SIZE = 10
_VALID_TRIAGE_REASONS: frozenset[str] = frozenset(
    {
        "clean_digital",
        "scanned_image",
        "dense_table",
        "chart_layout",
        "bijoy_broken_cmap",
        "blank",
    }
)


def _hash_embedding_text(text_value: str) -> str:
    return hashlib.sha256(text_value.encode("utf-8")).hexdigest()


def _clamp_embed_batch_size(configured: int) -> int:
    return max(_MIN_EMBED_BATCH_SIZE, min(MAX_EMBED_BATCH_SIZE, configured))


def _coerce_triage_reason(raw: str | None) -> TriageReason:
    if raw in _VALID_TRIAGE_REASONS:
        return raw  # type: ignore[return-value]
    return "scanned_image"


def _to_halfvec_values(vec: Sequence[float], expected_dim: int) -> HalfVector:
    if len(vec) != expected_dim:
        msg = f"Embedding vector length {len(vec)} does not match expected dim {expected_dim}."
        raise ProvenaValidationError(msg)
    return HalfVector([float(v) for v in vec])


async def _download_object_to_file(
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


async def _load_owner_embedding_config(
    session: AsyncSession,
    *,
    owner_principal: Principal | None,
    catalog: CatalogService,
) -> EmbeddingProfileConfig:
    if owner_principal is not None:
        owner_filter = (
            RoutingConfig.owner_user_id == owner_principal.user_id
            if owner_principal.user_id is not None
            else RoutingConfig.owner_session_id == owner_principal.session_id
        )
        routing = (
            await session.execute(
                select(RoutingConfig).where(owner_filter, RoutingConfig.role == "embedding")
            )
        ).scalar_one_or_none()
        if routing is not None:
            ep_cfg = catalog.get_embedding_profile_by_model(routing.provider_id, routing.model_id)
            if ep_cfg is not None and ep_cfg.enabled:
                return ep_cfg

    default_cfg = catalog.default_embedding_profile()
    if default_cfg is None:
        msg = "No enabled default embedding profile found in provider catalog."
        raise ProvenaValidationError(msg)
    return default_cfg


async def _upsert_embedding_profile_row(
    session: AsyncSession,
    cfg: EmbeddingProfileConfig,
    *,
    supported_dims: Sequence[int],
) -> EmbeddingProfile:
    if cfg.indexed_dims not in supported_dims or cfg.indexed_dims > MAX_HALFVEC_HNSW_DIMS:
        msg = (
            f"Embedding profile '{cfg.space_key}' dims {cfg.indexed_dims} "
            "are not in SUPPORTED_INDEXED_EMBEDDING_DIMS."
        )
        raise ProvenaValidationError(msg)

    stmt = pg_insert(EmbeddingProfile).values(
        id=uuid4(),
        provider_id=cfg.provider_id,
        model_id=cfg.model_id,
        dimensions=cfg.indexed_dims,
        normalization_mode=cfg.normalization_mode,
        space_key=cfg.space_key,
        is_active_default=cfg.is_active_default,
    )
    stmt = stmt.on_conflict_do_nothing(index_elements=["space_key"])
    await session.execute(stmt)
    return (
        await session.execute(
            select(EmbeddingProfile).where(EmbeddingProfile.space_key == cfg.space_key)
        )
    ).scalar_one()


async def resolve_target_embedding_profile(  # noqa: PLR0913
    session_factory: async_sessionmaker[AsyncSession],
    *,
    workspace_id: UUID,
    owner_principal: Principal | None,
    catalog: CatalogService,
    settings: Settings,
    explicit_profile_id: UUID | None = None,
    prefer_workspace_binding: bool = True,
) -> tuple[EmbeddingProfile, EmbeddingProfileConfig]:
    """Resolve and ensure DB existence of the target embedding profile for indexing/reindex."""
    supported = settings.SUPPORTED_INDEXED_EMBEDDING_DIMS
    async with session_factory() as session, session.begin():
        if explicit_profile_id is not None:
            db_prof = await session.get(EmbeddingProfile, explicit_profile_id)
            if db_prof is None:
                msg = "Target embedding_profile_id not found."
                raise ProvenaValidationError(msg)
            if db_prof.dimensions not in supported or db_prof.dimensions > MAX_HALFVEC_HNSW_DIMS:
                msg = f"Embedding profile dimensions {db_prof.dimensions} are not indexed."
                raise ProvenaValidationError(msg)
            cfg = catalog.get_embedding_profile_by_space_key(db_prof.space_key)
            if cfg is None:
                msg = f"Embedding profile '{db_prof.space_key}' is missing from provider catalog."
                raise ProvenaValidationError(msg)
            return db_prof, cfg

        if prefer_workspace_binding:
            ws = await session.get(Workspace, workspace_id)
            if ws is not None and ws.embedding_profile_id is not None:
                bound = await session.get(EmbeddingProfile, ws.embedding_profile_id)
                if bound is not None:
                    cfg = catalog.get_embedding_profile_by_space_key(bound.space_key)
                    if cfg is not None:
                        return bound, cfg

        chosen_cfg = await _load_owner_embedding_config(
            session, owner_principal=owner_principal, catalog=catalog
        )
        db_row = await _upsert_embedding_profile_row(session, chosen_cfg, supported_dims=supported)
        return db_row, chosen_cfg


async def _mark_document_status(  # noqa: PLR0913
    session_factory: async_sessionmaker[AsyncSession],
    *,
    document_id: UUID,
    status: str,
    doc_type: str | None = None,
    page_count: int | None = None,
    error_code: str | None = None,
    error_message: str | None = None,
) -> None:
    now = datetime.now(UTC)
    values: dict[str, Any] = {"status": status, "updated_at": now}
    if doc_type is not None:
        values["doc_type"] = doc_type
    if page_count is not None:
        values["page_count"] = page_count
    if error_code is not None:
        values["error_code"] = error_code
    if error_message is not None:
        values["error_message"] = error_message
    async with session_factory() as session, session.begin():
        await session.execute(
            update(Document)
            .where(Document.id == document_id, Document.status != "cancelled")
            .values(**values)
        )


async def _force_document_cancelled(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    document_id: UUID,
) -> None:
    now = datetime.now(UTC)
    async with session_factory() as session, session.begin():
        await session.execute(
            update(Document)
            .where(Document.id == document_id)
            .values(status="cancelled", updated_at=now)
        )


async def _upsert_page_row(  # noqa: PLR0913
    session_factory: async_sessionmaker[AsyncSession],
    *,
    workspace_id: UUID,
    document_id: UUID,
    page_number: int,
    extraction_mode: str | None,
    triage_reason: str | None,
    status: str,
    markdown_content: str,
    has_tables: bool = False,
    has_charts: bool = False,
    ocr_confidence: float | None = None,
    low_ocr_confidence: bool = False,
    increment_attempt: bool = True,
    last_error: str | None = None,
) -> None:
    now = datetime.now(UTC)
    stmt = pg_insert(DocumentPage).values(
        id=uuid4(),
        workspace_id=workspace_id,
        document_id=document_id,
        page_number=page_number,
        extraction_mode=extraction_mode,
        triage_reason=triage_reason,
        status=status,
        markdown_content=markdown_content,
        ocr_confidence=ocr_confidence,
        low_ocr_confidence=low_ocr_confidence,
        has_tables=has_tables,
        has_charts=has_charts,
        attempt_count=1 if increment_attempt else 0,
        last_error=last_error,
        updated_at=now,
    )
    update_set: dict[str, Any] = {
        "extraction_mode": extraction_mode,
        "triage_reason": triage_reason,
        "status": status,
        "markdown_content": markdown_content,
        "ocr_confidence": ocr_confidence,
        "low_ocr_confidence": low_ocr_confidence,
        "has_tables": has_tables,
        "has_charts": has_charts,
        "last_error": last_error,
        "updated_at": now,
    }
    if increment_attempt:
        update_set["attempt_count"] = DocumentPage.attempt_count + 1
    stmt = stmt.on_conflict_do_update(
        index_elements=["document_id", "page_number"],
        set_=update_set,
    )
    async with session_factory() as session, session.begin():
        await session.execute(stmt)


async def _load_existing_pages(
    session_factory: async_sessionmaker[AsyncSession],
    document_id: UUID,
) -> dict[int, DocumentPage]:
    async with session_factory() as session:
        rows = (
            (
                await session.execute(
                    select(DocumentPage)
                    .where(DocumentPage.document_id == document_id)
                    .order_by(DocumentPage.page_number.asc())
                )
            )
            .scalars()
            .all()
        )
    return {row.page_number: row for row in rows}


async def _seed_missing_page_rows(  # noqa: PLR0913
    session_factory: async_sessionmaker[AsyncSession],
    *,
    workspace_id: UUID,
    document_id: UUID,
    triage_results: Sequence[Any],
    existing_pages: Mapping[int, DocumentPage],
    reset_all: bool,
) -> None:
    """Seed queued page rows without overwriting already-ready/skipped pages on recovery."""
    now = datetime.now(UTC)
    async with session_factory() as session, session.begin():
        for tr in triage_results:
            existing = existing_pages.get(tr.page_number)
            if not reset_all and existing is not None and existing.status in {"ready", "skipped"}:
                continue
            target_status = "skipped" if tr.extraction_mode == "skipped_blank" else "queued"
            stmt = pg_insert(DocumentPage).values(
                id=uuid4(),
                workspace_id=workspace_id,
                document_id=document_id,
                page_number=tr.page_number,
                extraction_mode=tr.extraction_mode,
                triage_reason=tr.triage_reason,
                status=target_status,
                markdown_content="",
                low_ocr_confidence=False,
                has_tables=False,
                has_charts=False,
                attempt_count=0,
                last_error=None,
                updated_at=now,
            )
            if reset_all:
                stmt = stmt.on_conflict_do_update(
                    index_elements=["document_id", "page_number"],
                    set_={
                        "extraction_mode": tr.extraction_mode,
                        "triage_reason": tr.triage_reason,
                        "status": target_status,
                        "markdown_content": "",
                        "ocr_confidence": None,
                        "low_ocr_confidence": False,
                        "has_tables": False,
                        "has_charts": False,
                        "last_error": None,
                        "updated_at": now,
                    },
                )
            else:
                stmt = stmt.on_conflict_do_nothing(index_elements=["document_id", "page_number"])
            await session.execute(stmt)

        if reset_all and triage_results:
            max_page = max(tr.page_number for tr in triage_results)
            await session.execute(
                delete(DocumentPage).where(
                    DocumentPage.document_id == document_id,
                    DocumentPage.page_number > max_page,
                )
            )


async def _load_reusable_embeddings(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    document_id: UUID,
    filename: str,
    embedding_profile_id: UUID,
    expected_dim: int,
) -> dict[str, list[float]]:
    """Hash existing chunks via the shared ``format_embedding_text`` helper for vector reuse."""
    async with session_factory() as session:
        rows = (
            await session.execute(
                select(
                    DocumentChunk.section_heading,
                    DocumentChunk.content,
                    ChunkEmbedding.embedding,
                )
                .join(ChunkEmbedding, ChunkEmbedding.chunk_id == DocumentChunk.id)
                .where(
                    DocumentChunk.document_id == document_id,
                    ChunkEmbedding.embedding_profile_id == embedding_profile_id,
                    ChunkEmbedding.embedding_dim == expected_dim,
                )
            )
        ).all()

    cache: dict[str, list[float]] = {}
    for section_heading, content, embedding_vec in rows:
        emb_text = format_embedding_text(filename, section_heading, content)
        key = _hash_embedding_text(emb_text)
        raw_list = (
            list(embedding_vec.to_list())
            if hasattr(embedding_vec, "to_list")
            else list(embedding_vec)
        )
        if len(raw_list) == expected_dim:
            cache[key] = [float(v) for v in raw_list]
    return cache


async def _embed_drafts_batched(  # noqa: PLR0913
    drafts: Sequence[ChunkDraft],
    *,
    ctx: JobExecutionContext,
    owner_principal: Principal | None,
    workspace_id: UUID,
    profile_cfg: EmbeddingProfileConfig,
    reusable_vectors: Mapping[str, list[float]],
) -> list[list[float]]:
    """Reuse cached vectors for unchanged text hashes and embed missing chunks in 16-32 batches."""
    if not drafts:
        return []

    expected_dim = profile_cfg.indexed_dims
    resolved: dict[str, list[float]] = dict(reusable_vectors)
    missing_texts: list[str] = []
    missing_hashes: list[str] = []
    seen_missing: set[str] = set()

    for draft in drafts:
        h = _hash_embedding_text(draft.embedding_text)
        if h not in resolved and h not in seen_missing:
            seen_missing.add(h)
            missing_hashes.append(h)
            missing_texts.append(draft.embedding_text)

    batch_size = _clamp_embed_batch_size(profile_cfg.batch_size)
    for start in range(0, len(missing_texts), batch_size):
        if await ctx.check_cancelled():
            raise asyncio.CancelledError
        batch_texts = missing_texts[start : start + batch_size]
        batch_hashes = missing_hashes[start : start + batch_size]
        response = await ctx.model_router.embed(
            EmbeddingRequest(
                texts=tuple(batch_texts),
                profile=profile_cfg,
                input_type="document",
            ),
            principal=owner_principal,
            workspace_id=workspace_id,
        )
        if len(response.vectors) != len(batch_hashes):
            msg = (
                f"Embedding provider returned {len(response.vectors)} vectors "
                f"for {len(batch_hashes)} texts."
            )
            raise ProvenaValidationError(msg)
        for h, vec in zip(batch_hashes, response.vectors, strict=True):
            if len(vec) != expected_dim:
                msg = f"Embedding dim {len(vec)} does not match expected {expected_dim}."
                raise ProvenaValidationError(msg)
            resolved[h] = [float(v) for v in vec]

    return [resolved[_hash_embedding_text(d.embedding_text)] for d in drafts]


def _compute_terminal_doc_status(pages: Sequence[DocumentPage]) -> str:
    if not pages:
        return "failed"
    ready_count = sum(1 for p in pages if p.status == "ready")
    skipped_count = sum(1 for p in pages if p.status == "skipped")
    failed_count = sum(1 for p in pages if p.status == "failed")
    pending_count = sum(1 for p in pages if p.status == "pending_vision_limit")

    if pending_count > 0:
        return "pending_vision_limit"
    if failed_count > 0:
        return "partial" if ready_count > 0 else "failed"
    if ready_count > 0 or skipped_count > 0:
        return "ready"
    return "failed"


async def _index_ready_pages_and_finalize(  # noqa: C901, PLR0912, PLR0913, PLR0915
    ctx: JobExecutionContext,
    *,
    document_id: UUID,
    workspace_id: UUID,
    owner_principal: Principal | None,
    pdf_creation_date: str | None = None,
    parsed_tables_by_page: Mapping[int, tuple[ParsedTable, ...]] | None = None,
    default_table_group_id: str | None = None,
) -> None:
    if await ctx.check_cancelled():
        await _force_document_cancelled(ctx.session_factory, document_id=document_id)
        raise asyncio.CancelledError

    async with ctx.session_factory() as session:
        doc = await session.get(Document, document_id)
        if doc is None:
            return
        filename = doc.filename
        tags = list(doc.tags or [])
        existing_date_source: Literal["auto", "user"] = (
            "user" if doc.date_source == "user" else "auto"
        )
        existing_doc_date = doc.document_date
        existing_doc_year = doc.document_year
        all_pages = list(
            (
                await session.execute(
                    select(DocumentPage)
                    .where(DocumentPage.document_id == document_id)
                    .order_by(DocumentPage.page_number.asc())
                )
            )
            .scalars()
            .all()
        )

    ready_pages = [p for p in all_pages if p.status == "ready"]
    digital_ready = [p for p in ready_pages if p.extraction_mode == "digital"]

    # Strip chrome strictly on digital pages so Vision provena-asset refs are untouched.
    digital_cleanup_inputs: list[PageCleanupInput] = []
    tables_map: dict[int, tuple[ParsedTable, ...]] = dict(parsed_tables_by_page or {})
    for page in digital_ready:
        if page.page_number not in tables_map:
            tables_map[page.page_number] = extract_gfm_tables_from_markdown(
                page.markdown_content, page_number=page.page_number
            )
        digital_cleanup_inputs.append(
            PageCleanupInput(
                page_number=page.page_number,
                raw_text=page.markdown_content,
                tables=tables_map[page.page_number],
                extraction_mode="digital",
            )
        )

    cleaned_digital_by_num: dict[int, CleanedPage] = {}
    stitched_tables: tuple[StitchedTableBlock, ...] = ()
    if digital_cleanup_inputs:
        cleanup_res = cleanup_document_pages(
            digital_cleanup_inputs,
            filename=filename,
            pdf_creation_date=pdf_creation_date,
            existing_date_source=existing_date_source,
            existing_document_date=existing_doc_date,
            existing_document_year=existing_doc_year,
        )
        cleaned_digital_by_num = {cp.page_number: cp for cp in cleanup_res.pages}
        stitched_tables = cleanup_res.stitched_tables

        # Persist chrome-stripped (strictly un-stitched) Markdown for digital pages.
        now_strip = datetime.now(UTC)
        async with ctx.session_factory() as session, session.begin():
            for orig in digital_ready:
                cleaned = cleaned_digital_by_num.get(orig.page_number)
                if cleaned is not None and cleaned.markdown_content != orig.markdown_content:
                    await session.execute(
                        update(DocumentPage)
                        .where(DocumentPage.id == orig.id)
                        .values(markdown_content=cleaned.markdown_content, updated_at=now_strip)
                    )

    pages_for_chunker: list[CleanedPage] = []
    page_ocr_flags: dict[int, bool] = {}
    for page in ready_pages:
        page_ocr_flags[page.page_number] = bool(page.low_ocr_confidence)
        if page.page_number in cleaned_digital_by_num:
            pages_for_chunker.append(cleaned_digital_by_num[page.page_number])
        else:
            pages_for_chunker.append(
                CleanedPage(
                    page_number=page.page_number,
                    markdown_content=page.markdown_content,
                    extraction_mode=page.extraction_mode or "vision",
                )
            )

    resolved_date = extract_document_date(
        page_texts=[p.markdown_content for p in pages_for_chunker[:2]],
        filename=filename,
        pdf_creation_date=pdf_creation_date,
        existing_date_source=existing_date_source,
        existing_document_date=existing_doc_date,
        existing_document_year=existing_doc_year,
    )

    drafts = chunk_document(
        pages_for_chunker,
        filename=filename,
        stitched_tables=stitched_tables,
        page_tables=tables_map,
        page_ocr_flags=page_ocr_flags,
        document_year=resolved_date.document_year,
        tags=tags,
        default_table_group_id=default_table_group_id,
    )

    db_profile: EmbeddingProfile | None = None
    vectors: list[list[float]] = []
    if drafts:
        db_profile, profile_cfg = await resolve_target_embedding_profile(
            ctx.session_factory,
            workspace_id=workspace_id,
            owner_principal=owner_principal,
            catalog=ctx.catalog,
            settings=ctx.settings,
            prefer_workspace_binding=True,
        )
        reusable = await _load_reusable_embeddings(
            ctx.session_factory,
            document_id=document_id,
            filename=filename,
            embedding_profile_id=db_profile.id,
            expected_dim=db_profile.dimensions,
        )
        vectors = await _embed_drafts_batched(
            drafts,
            ctx=ctx,
            owner_principal=owner_principal,
            workspace_id=workspace_id,
            profile_cfg=profile_cfg,
            reusable_vectors=reusable,
        )

    final_doc_status = _compute_terminal_doc_status(all_pages)
    now_final = datetime.now(UTC)

    # Atomic swap tx: verify cancel flag, bind profile, replace chunks+embeddings, finalize doc.
    async with ctx.session_factory() as session, session.begin():
        job_row = (
            await session.execute(
                select(
                    BackgroundJob.status,
                    BackgroundJob.progress_json["cancel_requested"].astext,
                ).where(BackgroundJob.id == ctx.job.id)
            )
        ).one_or_none()
        if job_row is None or job_row[0] == "cancelled" or job_row[1] == "true":
            await session.execute(
                update(Document)
                .where(Document.id == document_id)
                .values(status="cancelled", updated_at=now_final)
            )
            raise asyncio.CancelledError

        if db_profile is not None:
            ws = await session.get(Workspace, workspace_id)
            if ws is not None and ws.embedding_profile_id is None:
                ws.embedding_profile_id = db_profile.id
                ws.updated_at = now_final

        # Replace chunks & embeddings atomically (cascade removes old chunk_embeddings).
        await session.execute(delete(DocumentChunk).where(DocumentChunk.document_id == document_id))
        if drafts and db_profile is not None:
            new_chunk_ids = [uuid4() for _ in drafts]
            for cid, draft in zip(new_chunk_ids, drafts, strict=True):
                session.add(
                    DocumentChunk(
                        id=cid,
                        workspace_id=workspace_id,
                        document_id=document_id,
                        chunk_index=draft.chunk_index,
                        primary_page=draft.primary_page,
                        page_numbers=draft.page_numbers,
                        table_group_id=draft.table_group_id,
                        section_heading=draft.section_heading,
                        content=draft.content,
                        normalized_text=draft.normalized_text,
                        token_count=draft.token_count,
                        low_ocr_confidence=draft.low_ocr_confidence,
                        document_year=draft.document_year,
                        tags=draft.tags,
                        created_at=now_final,
                    )
                )
            await session.flush()
            for cid, vec in zip(new_chunk_ids, vectors, strict=True):
                session.add(
                    ChunkEmbedding(
                        chunk_id=cid,
                        embedding_profile_id=db_profile.id,
                        workspace_id=workspace_id,
                        embedding_dim=db_profile.dimensions,
                        embedding=_to_halfvec_values(vec, db_profile.dimensions),
                    )
                )

        doc_updates: dict[str, Any] = {
            "status": final_doc_status,
            "updated_at": now_final,
            "error_code": None if final_doc_status != "failed" else "INTERNAL_ERROR",
            "error_message": (
                None if final_doc_status != "failed" else "All document pages failed to parse."
            ),
        }
        if existing_date_source != "user":
            doc_updates["document_date"] = resolved_date.document_date
            doc_updates["document_year"] = resolved_date.document_year
            doc_updates["date_source"] = "auto"

        await session.execute(
            update(Document).where(Document.id == document_id).values(**doc_updates)
        )

    await ctx.report_progress(
        {
            "stage": final_doc_status,
            "ready_pages": sum(1 for p in all_pages if p.status == "ready"),
            "failed_pages": sum(1 for p in all_pages if p.status == "failed"),
            "pending_vision_pages": sum(1 for p in all_pages if p.status == "pending_vision_limit"),
            "chunk_count": len(drafts),
        }
    )


async def _process_digital_pages_with_escalation(  # noqa: PLR0913
    ctx: JobExecutionContext,
    *,
    pdf_path: Path,
    workspace_id: UUID,
    document_id: UUID,
    digital_triage: Sequence[Any],
    existing_pages: Mapping[int, DocumentPage],
    reset_all: bool,
) -> tuple[dict[int, tuple[ParsedTable, ...]], list[VisionPageInput]]:
    """Parse digital pages in bounded batches, committing each page and escalating dense tables."""
    to_parse = [
        tr
        for tr in digital_triage
        if reset_all
        or existing_pages.get(tr.page_number) is None
        or existing_pages[tr.page_number].status not in {"ready", "skipped"}
    ]
    tables_by_page: dict[int, tuple[ParsedTable, ...]] = {}
    escalated_vision: list[VisionPageInput] = []
    if not to_parse:
        return tables_by_page, escalated_vision

    triage_by_num = {tr.page_number: tr for tr in to_parse}
    page_nums = sorted(triage_by_num.keys())

    for start in range(0, len(page_nums), _DIGITAL_PARSE_BATCH_SIZE):
        if await ctx.check_cancelled():
            await _force_document_cancelled(ctx.session_factory, document_id=document_id)
            raise asyncio.CancelledError

        batch = page_nums[start : start + _DIGITAL_PARSE_BATCH_SIZE]
        parsed_pages = await parse_digital_pdf_pages(
            pdf_path,
            pages=batch,
            semaphore=ctx.heavy_task_semaphore,
            isolation_mode=ctx.settings.PDF_ISOLATION_MODE,
            batch_size=_DIGITAL_PARSE_BATCH_SIZE,
        )
        for parsed in parsed_pages:
            if await ctx.check_cancelled():
                await _force_document_cancelled(ctx.session_factory, document_id=document_id)
                raise asyncio.CancelledError

            tri = triage_by_num[parsed.page_number]
            for tbl in parsed.tables:
                tri = escalate_dense_table_to_vision(
                    tri,
                    column_count=tbl.column_count,
                    row_count=len(tbl.rows) + 1,
                    empty_cell_ratio=tbl.empty_cell_ratio,
                )
            if tri.extraction_mode == "vision":
                escalated_vision.append(
                    VisionPageInput(
                        page_number=parsed.page_number,
                        triage_reason=tri.triage_reason,
                        pdf_path=pdf_path,
                    )
                )
                continue

            tables_by_page[parsed.page_number] = parsed.tables
            await _upsert_page_row(
                ctx.session_factory,
                workspace_id=workspace_id,
                document_id=document_id,
                page_number=parsed.page_number,
                extraction_mode="digital",
                triage_reason=tri.triage_reason,
                status="ready",
                markdown_content=parsed.markdown_content,
                has_tables=parsed.has_tables,
                has_charts=False,
            )
        await ctx.report_progress({"stage": "processing", "last_digital_page": batch[-1]})

    return tables_by_page, escalated_vision


async def _run_vision_batch_with_progress(  # noqa: PLR0913
    ctx: JobExecutionContext,
    *,
    vision_inputs: Sequence[VisionPageInput],
    workspace_id: UUID,
    document_id: UUID,
    owner_principal: Principal | None,
    max_vision_pages: int | None = None,
    bypass_vision_limit: bool = False,
) -> None:
    if not vision_inputs:
        return

    async def _on_page_done(result: VisionPageResult) -> None:
        await ctx.report_progress(
            {
                "stage": "vision",
                "last_vision_page": result.page_number,
                "last_vision_status": result.status,
            }
        )

    try:
        await parse_vision_pages(
            vision_inputs,
            workspace_id=workspace_id,
            document_id=document_id,
            model_router=ctx.model_router,
            settings=ctx.settings,
            heavy_task_semaphore=ctx.heavy_task_semaphore,
            storage=ctx.storage,
            session_factory=ctx.session_factory,
            principal=owner_principal,
            max_vision_pages=max_vision_pages,
            bypass_vision_limit=bypass_vision_limit,
            verify_byok_owner=True,
            crop_format="png",
            persist_page_render=True,
            should_cancel=ctx.check_cancelled,
            on_page_done=_on_page_done,
        )
    except asyncio.CancelledError:
        await _force_document_cancelled(ctx.session_factory, document_id=document_id)
        raise


async def _ingest_pdf_full_or_resume(  # noqa: PLR0913
    ctx: JobExecutionContext,
    *,
    pdf_path: Path,
    workspace_id: UUID,
    document_id: UUID,
    owner_principal: Principal | None,
    reset_all: bool,
) -> str | None:
    await _mark_document_status(ctx.session_factory, document_id=document_id, status="triage")
    await ctx.report_progress({"stage": "triage"})

    probe = await probe_pdf_async(
        pdf_path,
        semaphore=ctx.heavy_task_semaphore,
        isolation_mode=ctx.settings.PDF_ISOLATION_MODE,
        max_total_pages=ctx.settings.MAX_TOTAL_PAGES_PER_DOC,
    )
    inspections = await inspect_pdf_batched(
        pdf_path,
        semaphore=ctx.heavy_task_semaphore,
        batch_size=_PDF_INSPECT_BATCH_SIZE,
        isolation_mode=ctx.settings.PDF_ISOLATION_MODE,
        max_total_pages=ctx.settings.MAX_TOTAL_PAGES_PER_DOC,
    )
    triage_results = triage_pages(
        inspections,
        config=TriageConfig(
            bijoy_detection_mode=ctx.settings.BIJOY_DETECTION_MODE,
            bijoy_converter_hook_enabled=ctx.settings.BIJOY_CONVERTER_HOOK_ENABLED,
        ),
    )
    doc_type = classify_document_type(triage_results)
    existing_pages = await _load_existing_pages(ctx.session_factory, document_id)
    await _seed_missing_page_rows(
        ctx.session_factory,
        workspace_id=workspace_id,
        document_id=document_id,
        triage_results=triage_results,
        existing_pages=existing_pages,
        reset_all=reset_all,
    )
    await _mark_document_status(
        ctx.session_factory,
        document_id=document_id,
        status="processing",
        doc_type=doc_type,
        page_count=len(triage_results),
    )

    digital_triage = [tr for tr in triage_results if tr.extraction_mode == "digital"]
    vision_triage = [tr for tr in triage_results if tr.extraction_mode == "vision"]

    tables_by_page, escalated_vision = await _process_digital_pages_with_escalation(
        ctx,
        pdf_path=pdf_path,
        workspace_id=workspace_id,
        document_id=document_id,
        digital_triage=digital_triage,
        existing_pages=existing_pages,
        reset_all=reset_all,
    )

    vision_inputs: list[VisionPageInput] = list(escalated_vision)
    for tr in vision_triage:
        existing = existing_pages.get(tr.page_number)
        if not reset_all and existing is not None and existing.status in {"ready", "skipped"}:
            continue
        vision_inputs.append(
            VisionPageInput(
                page_number=tr.page_number,
                triage_reason=tr.triage_reason,
                pdf_path=pdf_path,
            )
        )

    await _run_vision_batch_with_progress(
        ctx,
        vision_inputs=vision_inputs,
        workspace_id=workspace_id,
        document_id=document_id,
        owner_principal=owner_principal,
    )

    await _index_ready_pages_and_finalize(
        ctx,
        document_id=document_id,
        workspace_id=workspace_id,
        owner_principal=owner_principal,
        pdf_creation_date=probe.metadata.get("creation_date"),
        parsed_tables_by_page=tables_by_page,
    )
    return probe.metadata.get("creation_date")


async def _retry_failed_pdf_pages(
    ctx: JobExecutionContext,
    *,
    pdf_path: Path,
    workspace_id: UUID,
    document_id: UUID,
    owner_principal: Principal | None,
) -> None:
    existing_pages = await _load_existing_pages(ctx.session_factory, document_id)
    failed_pages = [p for p in existing_pages.values() if p.status == "failed"]
    if not failed_pages:
        await _index_ready_pages_and_finalize(
            ctx,
            document_id=document_id,
            workspace_id=workspace_id,
            owner_principal=owner_principal,
        )
        return

    await _mark_document_status(ctx.session_factory, document_id=document_id, status="processing")
    failed_digital = [p for p in failed_pages if p.extraction_mode == "digital"]
    failed_vision = [p for p in failed_pages if p.extraction_mode != "digital"]
    tables_by_page: dict[int, tuple[ParsedTable, ...]] = {}

    if failed_digital:
        dig_pages = await parse_digital_pdf_pages(
            pdf_path,
            pages=[p.page_number for p in failed_digital],
            semaphore=ctx.heavy_task_semaphore,
            isolation_mode=ctx.settings.PDF_ISOLATION_MODE,
            batch_size=_DIGITAL_PARSE_BATCH_SIZE,
        )
        for parsed in dig_pages:
            if await ctx.check_cancelled():
                await _force_document_cancelled(ctx.session_factory, document_id=document_id)
                raise asyncio.CancelledError
            tables_by_page[parsed.page_number] = parsed.tables
            await _upsert_page_row(
                ctx.session_factory,
                workspace_id=workspace_id,
                document_id=document_id,
                page_number=parsed.page_number,
                extraction_mode="digital",
                triage_reason="clean_digital",
                status="ready",
                markdown_content=parsed.markdown_content,
                has_tables=parsed.has_tables,
            )

    if failed_vision:
        vision_inputs = [
            VisionPageInput(
                page_number=p.page_number,
                triage_reason=_coerce_triage_reason(p.triage_reason),
                pdf_path=pdf_path,
            )
            for p in failed_vision
        ]
        await _run_vision_batch_with_progress(
            ctx,
            vision_inputs=vision_inputs,
            workspace_id=workspace_id,
            document_id=document_id,
            owner_principal=owner_principal,
        )

    await _index_ready_pages_and_finalize(
        ctx,
        document_id=document_id,
        workspace_id=workspace_id,
        owner_principal=owner_principal,
        parsed_tables_by_page=tables_by_page,
    )


async def run_document_ingestion(
    ctx: JobExecutionContext,
    payload: IngestDocumentPayload,
) -> None:
    """Execute checkpointed ingestion (initial, retry_failed_pages, or reindex_document)."""
    async with ctx.session_factory() as session:
        doc = await session.get(Document, payload.document_id)
        if doc is None:
            logger.info("ingest_document_missing_skip", document_id=str(payload.document_id))
            return
        workspace_id = doc.workspace_id
        doc_type = doc.doc_type
        storage_key = doc.original_storage_key

    owner_principal = await resolve_job_owner_principal(
        ctx.session_factory,
        workspace_id=workspace_id,
        fallback_user_id=payload.owner_user_id,
        fallback_session_id=payload.owner_session_id,
    )

    if await ctx.check_cancelled():
        await _force_document_cancelled(ctx.session_factory, document_id=payload.document_id)
        raise asyncio.CancelledError

    with tempfile.TemporaryDirectory(prefix="provena-ingest-") as tmp_dir:
        local_path = Path(tmp_dir) / "source_file"
        await _download_object_to_file(ctx.storage, storage_key, local_path)

        if doc_type in {"digital", "scanned", "mixed"}:
            if payload.mode == "retry_failed_pages":
                await _retry_failed_pdf_pages(
                    ctx,
                    pdf_path=local_path,
                    workspace_id=workspace_id,
                    document_id=payload.document_id,
                    owner_principal=owner_principal,
                )
            else:
                await _ingest_pdf_full_or_resume(
                    ctx,
                    pdf_path=local_path,
                    workspace_id=workspace_id,
                    document_id=payload.document_id,
                    owner_principal=owner_principal,
                    reset_all=(payload.mode == "reindex_document"),
                )
            return

        if doc_type == "image":
            existing_pages = await _load_existing_pages(ctx.session_factory, payload.document_id)
            p1 = existing_pages.get(1)
            need_parse = (
                payload.mode == "reindex_document"
                or p1 is None
                or (payload.mode == "retry_failed_pages" and p1.status == "failed")
                or (payload.mode == "initial" and p1.status != "ready")
            )
            await _mark_document_status(
                ctx.session_factory,
                document_id=payload.document_id,
                status="processing",
                page_count=1,
            )
            if need_parse:
                await _run_vision_batch_with_progress(
                    ctx,
                    vision_inputs=[
                        VisionPageInput(
                            page_number=1,
                            triage_reason="scanned_image",
                            image_path=local_path,
                        )
                    ],
                    workspace_id=workspace_id,
                    document_id=payload.document_id,
                    owner_principal=owner_principal,
                )
            await _index_ready_pages_and_finalize(
                ctx,
                document_id=payload.document_id,
                workspace_id=workspace_id,
                owner_principal=owner_principal,
            )
            return

        if doc_type == "csv":
            await _mark_document_status(
                ctx.session_factory,
                document_id=payload.document_id,
                status="processing",
                page_count=1,
            )
            csv_res = await parse_csv_file(local_path)
            await _upsert_page_row(
                ctx.session_factory,
                workspace_id=workspace_id,
                document_id=payload.document_id,
                page_number=1,
                extraction_mode="text_direct",
                triage_reason="clean_digital",
                status="ready",
                markdown_content=csv_res.markdown_content,
                has_tables=bool(csv_res.row_count or csv_res.headers),
            )
            await _index_ready_pages_and_finalize(
                ctx,
                document_id=payload.document_id,
                workspace_id=workspace_id,
                owner_principal=owner_principal,
                default_table_group_id=csv_res.table_group_id,
            )
            return

        # markdown / text
        await _mark_document_status(
            ctx.session_factory,
            document_id=payload.document_id,
            status="processing",
            page_count=1,
        )
        text_res = await parse_text_file(local_path)
        await _upsert_page_row(
            ctx.session_factory,
            workspace_id=workspace_id,
            document_id=payload.document_id,
            page_number=1,
            extraction_mode="text_direct",
            triage_reason="clean_digital",
            status="ready",
            markdown_content=text_res.markdown_content,
            has_tables=False,
        )
        await _index_ready_pages_and_finalize(
            ctx,
            document_id=payload.document_id,
            workspace_id=workspace_id,
            owner_principal=owner_principal,
        )


async def run_continue_vision(
    ctx: JobExecutionContext,
    payload: ContinueVisionPayload,
) -> None:
    """Resume strictly ``pending_vision_limit`` pages up to the next batch cap or BYOK bypass."""
    async with ctx.session_factory() as session:
        doc = await session.get(Document, payload.document_id)
        if doc is None:
            return
        workspace_id = doc.workspace_id
        doc_type = doc.doc_type
        storage_key = doc.original_storage_key

    owner_principal = await resolve_job_owner_principal(
        ctx.session_factory,
        workspace_id=workspace_id,
        fallback_user_id=payload.owner_user_id,
        fallback_session_id=payload.owner_session_id,
    )

    existing_pages = await _load_existing_pages(ctx.session_factory, payload.document_id)
    pending_pages = [p for p in existing_pages.values() if p.status == "pending_vision_limit"]
    if not pending_pages:
        await _index_ready_pages_and_finalize(
            ctx,
            document_id=payload.document_id,
            workspace_id=workspace_id,
            owner_principal=owner_principal,
        )
        return

    await _mark_document_status(
        ctx.session_factory, document_id=payload.document_id, status="processing"
    )
    with tempfile.TemporaryDirectory(prefix="provena-cont-vis-") as tmp_dir:
        local_path = Path(tmp_dir) / "source_file"
        await _download_object_to_file(ctx.storage, storage_key, local_path)
        vision_inputs = [
            VisionPageInput(
                page_number=p.page_number,
                triage_reason=_coerce_triage_reason(p.triage_reason),
                pdf_path=local_path if doc_type != "image" else None,
                image_path=local_path if doc_type == "image" else None,
            )
            for p in sorted(pending_pages, key=lambda row: row.page_number)
        ]
        await _run_vision_batch_with_progress(
            ctx,
            vision_inputs=vision_inputs,
            workspace_id=workspace_id,
            document_id=payload.document_id,
            owner_principal=owner_principal,
            max_vision_pages=payload.max_pages,
            bypass_vision_limit=payload.use_byok_override,
        )

    await _index_ready_pages_and_finalize(
        ctx,
        document_id=payload.document_id,
        workspace_id=workspace_id,
        owner_principal=owner_principal,
    )


async def _iter_workspace_chunk_batches(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    workspace_id: UUID,
    batch_size: int,
) -> AsyncIterator[list[tuple[UUID, str, str | None, str]]]:
    """Stream ``(chunk_id, filename, section_heading, content)`` without loading full corpus."""
    offset = 0
    while True:
        async with session_factory() as session:
            rows = (
                await session.execute(
                    select(
                        DocumentChunk.id,
                        Document.filename,
                        DocumentChunk.section_heading,
                        DocumentChunk.content,
                    )
                    .join(Document, Document.id == DocumentChunk.document_id)
                    .where(DocumentChunk.workspace_id == workspace_id)
                    .order_by(DocumentChunk.document_id.asc(), DocumentChunk.chunk_index.asc())
                    .offset(offset)
                    .limit(batch_size)
                )
            ).all()
        if not rows:
            return
        yield [(cid, fname, heading, content) for cid, fname, heading, content in rows]
        offset += len(rows)


async def run_workspace_reindex(
    ctx: JobExecutionContext,
    payload: ReindexWorkspacePayload,
) -> None:
    """Atomic blue/green workspace re-index (zero empty-search window, handles 0-chunk swap)."""
    async with ctx.session_factory() as session:
        ws = await session.get(Workspace, payload.workspace_id)
        if ws is None:
            msg = f"Workspace '{payload.workspace_id}' not found."
            raise NotFoundError(msg)
        old_profile_id = ws.embedding_profile_id
        total_chunks = int(
            (
                await session.execute(
                    select(func.count(DocumentChunk.id)).where(
                        DocumentChunk.workspace_id == payload.workspace_id
                    )
                )
            ).scalar_one()
            or 0
        )

    owner_principal = await resolve_job_owner_principal(
        ctx.session_factory,
        workspace_id=payload.workspace_id,
        fallback_user_id=payload.owner_user_id,
        fallback_session_id=payload.owner_session_id,
    )
    target_profile, target_cfg = await resolve_target_embedding_profile(
        ctx.session_factory,
        workspace_id=payload.workspace_id,
        owner_principal=owner_principal,
        catalog=ctx.catalog,
        settings=ctx.settings,
        explicit_profile_id=payload.target_embedding_profile_id,
        prefer_workspace_binding=False,
    )

    batch_size = _clamp_embed_batch_size(target_cfg.batch_size)
    embedded_count = 0

    await ctx.report_progress(
        {
            "stage": "embedding",
            "total_chunks": total_chunks,
            "embedded_chunks": 0,
            "target_embedding_profile_id": str(target_profile.id),
        }
    )

    # Phase 1: Insert target-profile rows while old profile continues serving untouched.
    async for batch in _iter_workspace_chunk_batches(
        ctx.session_factory,
        workspace_id=payload.workspace_id,
        batch_size=batch_size,
    ):
        if await ctx.check_cancelled():
            raise asyncio.CancelledError

        texts = [
            format_embedding_text(fname, heading, content) for _, fname, heading, content in batch
        ]
        response = await ctx.model_router.embed(
            EmbeddingRequest(
                texts=tuple(texts),
                profile=target_cfg,
                input_type="document",
            ),
            principal=owner_principal,
            workspace_id=payload.workspace_id,
        )
        if len(response.vectors) != len(batch):
            msg = (
                f"Embedding provider returned {len(response.vectors)} vectors "
                f"for {len(batch)} workspace chunks."
            )
            raise ProvenaValidationError(msg)

        async with ctx.session_factory() as session, session.begin():
            for (chunk_id, _, _, _), vec in zip(batch, response.vectors, strict=True):
                halfvec = _to_halfvec_values(vec, target_profile.dimensions)
                upsert_stmt = pg_insert(ChunkEmbedding).values(
                    chunk_id=chunk_id,
                    embedding_profile_id=target_profile.id,
                    workspace_id=payload.workspace_id,
                    embedding_dim=target_profile.dimensions,
                    embedding=halfvec,
                )
                upsert_stmt = upsert_stmt.on_conflict_do_update(
                    index_elements=["chunk_id", "embedding_profile_id"],
                    set_={
                        "embedding_dim": target_profile.dimensions,
                        "embedding": halfvec,
                    },
                )
                await session.execute(upsert_stmt)

        embedded_count += len(batch)
        await ctx.report_progress(
            {
                "stage": "embedding",
                "total_chunks": total_chunks,
                "embedded_chunks": embedded_count,
            }
        )

    if await ctx.check_cancelled():
        raise asyncio.CancelledError

    # Phase 2: Atomic swap TX (also runs for 0-chunk workspaces!).
    now_swap = datetime.now(UTC)
    async with ctx.session_factory() as session, session.begin():
        await session.execute(
            update(Workspace)
            .where(Workspace.id == payload.workspace_id)
            .values(
                embedding_profile_id=target_profile.id,
                reindex_required=False,
                updated_at=now_swap,
            )
        )

    # Phase 3: Purge stale profile rows strictly AFTER the swap commits.
    purged_rows = 0
    if old_profile_id is None or old_profile_id != target_profile.id:
        async with ctx.session_factory() as session, session.begin():
            res = await session.execute(
                delete(ChunkEmbedding).where(
                    ChunkEmbedding.workspace_id == payload.workspace_id,
                    ChunkEmbedding.embedding_profile_id != target_profile.id,
                )
            )
            purged_rows = int(getattr(res, "rowcount", 0) or 0)

    await ctx.report_progress(
        {
            "stage": "complete",
            "total_chunks": total_chunks,
            "embedded_chunks": embedded_count,
            "swapped_profile_id": str(target_profile.id),
            "purged_old_rows": purged_rows,
        }
    )
