from __future__ import annotations

import contextlib
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

from sqlalchemy import select

from provena.core.errors import DemoReadOnlyError, NotFoundError
from provena.db.models.document import (
    ChunkEmbedding,
    Document,
    DocumentAsset,
    DocumentChunk,
    DocumentPage,
    DocumentRelation,
)
from provena.db.models.eval import EvalCase, EvalDataset
from provena.db.models.workspace import Workspace
from provena.ingestion.validation import (
    ACTIVE_DOCUMENT_EXCLUDED_STATUSES,
    build_safe_object_headers,
    get_extension,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from provena.storage.base import ObjectStorage

_PROVENA_ASSET_RE = re.compile(r"provena-asset:([0-9a-fA-F-]{36})")
_IMAGE_MIME_BY_EXT: dict[str, str] = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}


@dataclass(frozen=True)
class ClonedDocumentSummary:
    """Compact summary of a cloned sample document matching master-api-contract.md §7.4."""

    id: UUID
    filename: str
    doc_type: str
    page_count: int
    status: str


@dataclass(frozen=True)
class CloneSampleResult:
    """Summary returned by POST /workspaces/{workspace_id}/load-sample."""

    workspace_id: UUID
    cloned_documents: int
    cloned_document_count: int
    documents: list[ClonedDocumentSummary]
    skipped_documents: int
    cloned_pages: int
    cloned_assets: int
    cloned_chunks: int
    cloned_embeddings: int
    cloned_relations: int
    cloned_eval_datasets: int
    cloned_eval_cases: int
    reindex_required: bool


def _rewrite_asset_links(markdown: str, asset_id_map: dict[UUID, UUID]) -> str:
    if not markdown or not asset_id_map:
        return markdown

    def _replace(match: re.Match[str]) -> str:
        raw_id = match.group(1)
        try:
            old_uuid = UUID(raw_id)
        except ValueError:
            return match.group(0)
        new_uuid = asset_id_map.get(old_uuid)
        if new_uuid is None:
            return match.group(0)
        return f"provena-asset:{new_uuid}"

    return _PROVENA_ASSET_RE.sub(_replace, markdown)


def _remap_uuid_str(raw: Any, doc_id_map: dict[UUID, UUID]) -> Any:
    if not isinstance(raw, str):
        return raw
    try:
        old_id = UUID(raw)
    except ValueError:
        return raw
    mapped = doc_id_map.get(old_id)
    return str(mapped) if mapped is not None else raw


def _remap_expected_sources(
    sources: list[dict[str, Any]],
    doc_id_map: dict[UUID, UUID],
) -> list[dict[str, Any]]:
    remapped: list[dict[str, Any]] = []
    for item in sources:
        copied = dict(item)
        for key in ("document_id", "doc_id"):
            if key in copied:
                copied[key] = _remap_uuid_str(copied[key], doc_id_map)
        if isinstance(copied.get("document_ids"), list):
            copied["document_ids"] = [
                _remap_uuid_str(val, doc_id_map) for val in copied["document_ids"]
            ]
        remapped.append(copied)
    return remapped


async def _copy_storage_object(
    storage: ObjectStorage,
    *,
    source_key: str,
    target_key: str,
    content_type: str,
    content_disposition: str | None = None,
) -> None:
    stream = storage.get_stream(source_key)
    await storage.put_stream(
        target_key,
        stream,
        content_type=content_type,
        content_disposition=content_disposition,
    )


async def clone_demo_corpus_to_workspace(  # noqa: C901, PLR0912, PLR0915
    db: AsyncSession,
    storage: ObjectStorage,
    target_workspace: Workspace,
) -> CloneSampleResult:
    """Clone canonical Demo documents, pages, assets, chunks, embeddings, relations,
    and Golden Eval Dataset cases (without runs) into ``target_workspace`` with zero
    ``ModelRouter`` calls.

    Idempotent on repeat calls: skips documents whose ``content_sha256`` is already active
    in ``target_workspace`` and avoids duplicating cloned sample eval datasets.
    """
    if target_workspace.is_demo:
        msg = "Cannot clone sample documents into the canonical Demo Workspace."
        raise DemoReadOnlyError(msg)

    target_ws_id = target_workspace.id

    demo_ws = (
        await db.execute(select(Workspace).where(Workspace.is_demo.is_(True)).limit(1))
    ).scalar_one_or_none()
    if demo_ws is None:
        msg = "Canonical Demo Workspace is not seeded."
        raise NotFoundError(msg)

    demo_ws_id = demo_ws.id
    demo_embedding_profile_id = demo_ws.embedding_profile_id

    demo_docs = (
        (
            await db.execute(
                select(Document)
                .where(
                    Document.workspace_id == demo_ws_id,
                    Document.status.notin_(ACTIVE_DOCUMENT_EXCLUDED_STATUSES),
                )
                .order_by(Document.created_at.asc(), Document.id.asc())
            )
        )
        .scalars()
        .all()
    )

    existing_active_rows = (
        await db.execute(
            select(Document.content_sha256, Document.id).where(
                Document.workspace_id == target_ws_id,
                Document.status.notin_(ACTIVE_DOCUMENT_EXCLUDED_STATUSES),
            )
        )
    ).all()
    existing_sha_to_id: dict[str, UUID] = {row[0]: row[1] for row in existing_active_rows}

    docs_to_clone = [d for d in demo_docs if d.content_sha256 not in existing_sha_to_id]
    skipped_documents = len(demo_docs) - len(docs_to_clone)

    doc_id_map: dict[UUID, UUID] = {}
    for d in demo_docs:
        if d.content_sha256 in existing_sha_to_id:
            doc_id_map[d.id] = existing_sha_to_id[d.content_sha256]
        else:
            doc_id_map[d.id] = uuid4()

    # Load child rows for documents being cloned.
    clone_source_ids = [d.id for d in docs_to_clone]
    demo_assets: list[DocumentAsset] = []
    demo_pages: list[DocumentPage] = []
    demo_chunks: list[DocumentChunk] = []
    demo_embeddings: list[ChunkEmbedding] = []

    if clone_source_ids:
        demo_assets = list(
            (
                await db.execute(
                    select(DocumentAsset).where(DocumentAsset.document_id.in_(clone_source_ids))
                )
            )
            .scalars()
            .all()
        )
        demo_pages = list(
            (
                await db.execute(
                    select(DocumentPage).where(DocumentPage.document_id.in_(clone_source_ids))
                )
            )
            .scalars()
            .all()
        )
        demo_chunks = list(
            (
                await db.execute(
                    select(DocumentChunk).where(DocumentChunk.document_id.in_(clone_source_ids))
                )
            )
            .scalars()
            .all()
        )
        if demo_chunks:
            chunk_ids = [c.id for c in demo_chunks]
            demo_embeddings = list(
                (
                    await db.execute(
                        select(ChunkEmbedding).where(ChunkEmbedding.chunk_id.in_(chunk_ids))
                    )
                )
                .scalars()
                .all()
            )

    demo_relations = list(
        (
            await db.execute(
                select(DocumentRelation).where(DocumentRelation.workspace_id == demo_ws_id)
            )
        )
        .scalars()
        .all()
    )
    demo_datasets = list(
        (await db.execute(select(EvalDataset).where(EvalDataset.workspace_id == demo_ws_id)))
        .scalars()
        .all()
    )
    existing_eval_names = set(
        (await db.execute(select(EvalDataset.name).where(EvalDataset.workspace_id == target_ws_id)))
        .scalars()
        .all()
    )
    datasets_to_clone = [ds for ds in demo_datasets if ds.name not in existing_eval_names]
    demo_eval_cases: list[EvalCase] = []
    if datasets_to_clone:
        ds_ids = [ds.id for ds in datasets_to_clone]
        demo_eval_cases = list(
            (await db.execute(select(EvalCase).where(EvalCase.dataset_id.in_(ds_ids))))
            .scalars()
            .all()
        )

    # Snapshot ORM attributes into plain values before rolling back the read transaction
    # so subsequent ObjectStorage IO and write transactions never trigger MissingGreenlet.
    doc_snapshots: list[dict[str, Any]] = [
        {
            "id": d.id,
            "filename": d.filename,
            "sanitized_filename": d.sanitized_filename,
            "content_sha256": d.content_sha256,
            "mime_type": d.mime_type,
            "doc_type": d.doc_type,
            "size_bytes": d.size_bytes,
            "page_count": d.page_count,
            "status": d.status,
            "tags": list(d.tags),
            "document_date": d.document_date,
            "document_year": d.document_year,
            "date_source": d.date_source,
            "version_label": d.version_label,
            "version_group_id": d.version_group_id,
            "original_storage_key": d.original_storage_key,
        }
        for d in docs_to_clone
    ]
    asset_snapshots: list[dict[str, Any]] = [
        {
            "id": a.id,
            "document_id": a.document_id,
            "page_number": a.page_number,
            "asset_type": a.asset_type,
            "crop_bbox_json": a.crop_bbox_json,
            "caption": a.caption,
            "storage_key": a.storage_key,
            "mime_type": a.mime_type,
            "byte_size": a.byte_size,
        }
        for a in demo_assets
    ]
    page_snapshots: list[dict[str, Any]] = [
        {
            "id": p.id,
            "document_id": p.document_id,
            "page_number": p.page_number,
            "extraction_mode": p.extraction_mode,
            "triage_reason": p.triage_reason,
            "status": p.status,
            "markdown_content": p.markdown_content,
            "ocr_confidence": p.ocr_confidence,
            "low_ocr_confidence": p.low_ocr_confidence,
            "has_tables": p.has_tables,
            "has_charts": p.has_charts,
            "render_storage_key": p.render_storage_key,
            "attempt_count": p.attempt_count,
        }
        for p in demo_pages
    ]
    chunk_snapshots: list[dict[str, Any]] = [
        {
            "id": c.id,
            "document_id": c.document_id,
            "chunk_index": c.chunk_index,
            "primary_page": c.primary_page,
            "page_numbers": list(c.page_numbers),
            "table_group_id": c.table_group_id,
            "section_heading": c.section_heading,
            "content": c.content,
            "normalized_text": c.normalized_text,
            "token_count": c.token_count,
            "low_ocr_confidence": c.low_ocr_confidence,
            "document_year": c.document_year,
            "tags": list(c.tags),
        }
        for c in demo_chunks
    ]
    embedding_snapshots: list[dict[str, Any]] = [
        {
            "chunk_id": emb.chunk_id,
            "embedding_profile_id": emb.embedding_profile_id,
            "embedding_dim": emb.embedding_dim,
            "embedding": list(emb.embedding),
        }
        for emb in demo_embeddings
    ]
    relation_snapshots: list[dict[str, Any]] = [
        {
            "source_document_id": rel.source_document_id,
            "target_document_id": rel.target_document_id,
            "relation_type": rel.relation_type,
            "created_by": rel.created_by,
        }
        for rel in demo_relations
    ]
    dataset_snapshots: list[dict[str, Any]] = [
        {"id": ds.id, "name": ds.name, "description": ds.description} for ds in datasets_to_clone
    ]
    case_snapshots: list[dict[str, Any]] = [
        {
            "dataset_id": case.dataset_id,
            "case_code": case.case_code,
            "category": case.category,
            "question": case.question,
            "expected_answer": case.expected_answer,
            "expected_sources_json": case.expected_sources_json,
            "should_abstain": case.should_abstain,
        }
        for case in demo_eval_cases
    ]

    # End read transaction before performing ObjectStorage IO.
    if db.in_transaction():
        await db.rollback()

    # Copy original documents, assets, and page renders into target workspace storage prefix.
    # Track copied keys so any subsequent failure cleans up orphaned objects best-effort.
    new_doc_storage_keys: dict[UUID, str] = {}
    asset_id_map: dict[UUID, UUID] = {}
    new_asset_storage_keys: dict[UUID, str] = {}
    new_render_storage_keys: dict[UUID, str] = {}
    version_group_map: dict[UUID, UUID] = {}
    copied_keys: list[str] = []

    try:
        for doc_s in doc_snapshots:
            new_doc_id = doc_id_map[doc_s["id"]]
            target_key = (
                f"workspaces/{target_ws_id}/documents/{new_doc_id}/{doc_s['sanitized_filename']}"
            )
            safe_headers = build_safe_object_headers(doc_s["sanitized_filename"], doc_s["doc_type"])
            await _copy_storage_object(
                storage,
                source_key=doc_s["original_storage_key"],
                target_key=target_key,
                content_type=safe_headers["Content-Type"],
                content_disposition=safe_headers["Content-Disposition"],
            )
            copied_keys.append(target_key)
            new_doc_storage_keys[doc_s["id"]] = target_key
            old_vg = doc_s["version_group_id"]
            if old_vg is not None and old_vg not in version_group_map:
                version_group_map[old_vg] = uuid4()

        for a in asset_snapshots:
            new_asset_id = uuid4()
            asset_id_map[a["id"]] = new_asset_id
            new_doc_id = doc_id_map[a["document_id"]]
            ext = get_extension(a["storage_key"]) or ".png"
            target_key = (
                f"workspaces/{target_ws_id}/documents/{new_doc_id}/assets/{new_asset_id}{ext}"
            )
            await _copy_storage_object(
                storage,
                source_key=a["storage_key"],
                target_key=target_key,
                content_type=a["mime_type"],
                content_disposition=f'inline; filename="{new_asset_id}{ext}"',
            )
            copied_keys.append(target_key)
            new_asset_storage_keys[a["id"]] = target_key

        for p in page_snapshots:
            if p["render_storage_key"]:
                new_doc_id = doc_id_map[p["document_id"]]
                ext = get_extension(p["render_storage_key"]) or ".png"
                target_key = (
                    f"workspaces/{target_ws_id}/documents/{new_doc_id}/"
                    f"renders/p{p['page_number']}{ext}"
                )
                render_mime = _IMAGE_MIME_BY_EXT.get(ext, "image/png")
                await _copy_storage_object(
                    storage,
                    source_key=p["render_storage_key"],
                    target_key=target_key,
                    content_type=render_mime,
                    content_disposition=f'inline; filename="page_{p["page_number"]}{ext}"',
                )
                copied_keys.append(target_key)
                new_render_storage_keys[p["id"]] = target_key

        # Persist all cloned DB rows atomically in one transaction.
        chunk_id_map: dict[UUID, UUID] = {c["id"]: uuid4() for c in chunk_snapshots}
        ds_id_map: dict[UUID, UUID] = {ds["id"]: uuid4() for ds in dataset_snapshots}
        reindex_required = False
        cloned_relations = 0

        async with db.begin():
            ws_row = (
                await db.execute(select(Workspace).where(Workspace.id == target_ws_id))
            ).scalar_one()

            if ws_row.embedding_profile_id is None and demo_embedding_profile_id is not None:
                ws_row.embedding_profile_id = demo_embedding_profile_id
            elif (
                ws_row.embedding_profile_id is not None
                and demo_embedding_profile_id is not None
                and ws_row.embedding_profile_id != demo_embedding_profile_id
            ):
                ws_row.reindex_required = True
                reindex_required = True
            else:
                reindex_required = ws_row.reindex_required

            for doc_s in doc_snapshots:
                old_vg = doc_s["version_group_id"]
                db.add(
                    Document(
                        id=doc_id_map[doc_s["id"]],
                        workspace_id=target_ws_id,
                        filename=doc_s["filename"],
                        sanitized_filename=doc_s["sanitized_filename"],
                        content_sha256=doc_s["content_sha256"],
                        mime_type=doc_s["mime_type"],
                        doc_type=doc_s["doc_type"],
                        size_bytes=doc_s["size_bytes"],
                        page_count=doc_s["page_count"],
                        status=doc_s["status"],
                        tags=doc_s["tags"],
                        document_date=doc_s["document_date"],
                        document_year=doc_s["document_year"],
                        date_source=doc_s["date_source"],
                        version_label=doc_s["version_label"],
                        version_group_id=version_group_map.get(old_vg) if old_vg else None,
                        original_storage_key=new_doc_storage_keys[doc_s["id"]],
                    )
                )

            for a in asset_snapshots:
                db.add(
                    DocumentAsset(
                        id=asset_id_map[a["id"]],
                        workspace_id=target_ws_id,
                        document_id=doc_id_map[a["document_id"]],
                        page_number=a["page_number"],
                        asset_type=a["asset_type"],
                        crop_bbox_json=a["crop_bbox_json"],
                        caption=a["caption"],
                        storage_key=new_asset_storage_keys[a["id"]],
                        mime_type=a["mime_type"],
                        byte_size=a["byte_size"],
                    )
                )

            for p in page_snapshots:
                db.add(
                    DocumentPage(
                        id=uuid4(),
                        workspace_id=target_ws_id,
                        document_id=doc_id_map[p["document_id"]],
                        page_number=p["page_number"],
                        extraction_mode=p["extraction_mode"],
                        triage_reason=p["triage_reason"],
                        status=p["status"],
                        markdown_content=_rewrite_asset_links(p["markdown_content"], asset_id_map),
                        ocr_confidence=p["ocr_confidence"],
                        low_ocr_confidence=p["low_ocr_confidence"],
                        has_tables=p["has_tables"],
                        has_charts=p["has_charts"],
                        render_storage_key=new_render_storage_keys.get(p["id"]),
                        attempt_count=p["attempt_count"],
                        last_error=None,
                    )
                )

            for c in chunk_snapshots:
                db.add(
                    DocumentChunk(
                        id=chunk_id_map[c["id"]],
                        workspace_id=target_ws_id,
                        document_id=doc_id_map[c["document_id"]],
                        chunk_index=c["chunk_index"],
                        primary_page=c["primary_page"],
                        page_numbers=c["page_numbers"],
                        table_group_id=c["table_group_id"],
                        section_heading=c["section_heading"],
                        content=c["content"],
                        normalized_text=c["normalized_text"],
                        token_count=c["token_count"],
                        low_ocr_confidence=c["low_ocr_confidence"],
                        document_year=c["document_year"],
                        tags=c["tags"],
                    )
                )

            await db.flush()

            for emb in embedding_snapshots:
                db.add(
                    ChunkEmbedding(
                        chunk_id=chunk_id_map[emb["chunk_id"]],
                        embedding_profile_id=emb["embedding_profile_id"],
                        workspace_id=target_ws_id,
                        embedding_dim=emb["embedding_dim"],
                        embedding=emb["embedding"],
                    )
                )

            existing_rel_keys = {
                (r.source_document_id, r.target_document_id, r.relation_type)
                for r in (
                    await db.execute(
                        select(DocumentRelation).where(
                            DocumentRelation.workspace_id == target_ws_id
                        )
                    )
                )
                .scalars()
                .all()
            }
            for rel in relation_snapshots:
                new_src = doc_id_map.get(rel["source_document_id"])
                new_tgt = doc_id_map.get(rel["target_document_id"])
                if new_src is None or new_tgt is None or new_src == new_tgt:
                    continue
                edge_key = (new_src, new_tgt, rel["relation_type"])
                if edge_key in existing_rel_keys:
                    continue
                db.add(
                    DocumentRelation(
                        id=uuid4(),
                        workspace_id=target_ws_id,
                        source_document_id=new_src,
                        target_document_id=new_tgt,
                        relation_type=rel["relation_type"],
                        created_by=rel["created_by"],
                    )
                )
                existing_rel_keys.add(edge_key)
                cloned_relations += 1

            for ds in dataset_snapshots:
                db.add(
                    EvalDataset(
                        id=ds_id_map[ds["id"]],
                        workspace_id=target_ws_id,
                        name=ds["name"],
                        description=ds["description"],
                        is_seeded_demo=False,
                    )
                )

            await db.flush()

            for case in case_snapshots:
                db.add(
                    EvalCase(
                        id=uuid4(),
                        dataset_id=ds_id_map[case["dataset_id"]],
                        case_code=case["case_code"],
                        category=case["category"],
                        question=case["question"],
                        expected_answer=case["expected_answer"],
                        expected_sources_json=_remap_expected_sources(
                            case["expected_sources_json"], doc_id_map
                        ),
                        should_abstain=case["should_abstain"],
                    )
                )
    except BaseException:
        for key in copied_keys:
            with contextlib.suppress(Exception):
                await storage.delete(key)
        raise

    cloned_summaries = [
        ClonedDocumentSummary(
            id=doc_id_map[doc_s["id"]],
            filename=doc_s["filename"],
            doc_type=doc_s["doc_type"],
            page_count=doc_s["page_count"],
            status=doc_s["status"],
        )
        for doc_s in doc_snapshots
    ]
    return CloneSampleResult(
        workspace_id=target_ws_id,
        cloned_documents=len(doc_snapshots),
        cloned_document_count=len(doc_snapshots),
        documents=cloned_summaries,
        skipped_documents=skipped_documents,
        cloned_pages=len(page_snapshots),
        cloned_assets=len(asset_snapshots),
        cloned_chunks=len(chunk_snapshots),
        cloned_embeddings=len(embedding_snapshots),
        cloned_relations=cloned_relations,
        cloned_eval_datasets=len(dataset_snapshots),
        cloned_eval_cases=len(case_snapshots),
        reindex_required=reindex_required,
    )
