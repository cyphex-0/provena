from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID, uuid4

from fastapi import APIRouter
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, or_, select

from provena.api.deps import CsrfCheckDep, DbSessionDep, JobRunnerDep, PrincipalDep, StorageDep
from provena.auth.dependencies import get_workspace_for_mutation
from provena.core.errors import NotFoundError, ProvenaValidationError
from provena.db.models.chat import Conversation
from provena.db.models.document import Document
from provena.db.models.workspace import Workspace
from provena.jobs.repository import request_cancel_workspace_jobs

router = APIRouter(prefix="/workspaces", tags=["workspaces"])

_MAX_NAME_LEN = 120
_MAX_DESC_LEN = 500


class WorkspaceSummary(BaseModel):
    id: UUID
    name: str
    description: str | None
    is_demo: bool
    embedding_profile_id: UUID | None
    reindex_required: bool
    document_count: int
    ready_document_count: int
    created_at: datetime
    updated_at: datetime


class WorkspaceListResponse(BaseModel):
    items: list[WorkspaceSummary]


class WorkspaceCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=_MAX_NAME_LEN)
    description: str | None = Field(default=None, max_length=_MAX_DESC_LEN)


class WorkspaceUpdateRequest(BaseModel):
    name: str | None = None
    description: str | None = None


class WorkspaceDeleteResponse(BaseModel):
    deleted: bool
    workspace_id: UUID


def _clean_workspace_name(raw: str | None) -> str:
    if raw is None:
        msg = "Workspace name must not be empty."
        raise ProvenaValidationError(msg)
    cleaned = raw.strip()
    if not cleaned:
        msg = "Workspace name must not be empty."
        raise ProvenaValidationError(msg)
    if len(cleaned) > _MAX_NAME_LEN:
        msg = f"Workspace name must be at most {_MAX_NAME_LEN} characters."
        raise ProvenaValidationError(msg)
    return cleaned


def _clean_workspace_description(raw: str | None) -> str | None:
    if raw is None:
        return None
    cleaned = raw.strip()
    if len(cleaned) > _MAX_DESC_LEN:
        msg = f"Workspace description must be at most {_MAX_DESC_LEN} characters."
        raise ProvenaValidationError(msg)
    return cleaned or None


def _build_summary(
    workspace: Workspace,
    *,
    document_count: int,
    ready_document_count: int,
) -> WorkspaceSummary:
    return WorkspaceSummary(
        id=workspace.id,
        name=workspace.name,
        description=workspace.description,
        is_demo=workspace.is_demo,
        embedding_profile_id=workspace.embedding_profile_id,
        reindex_required=workspace.reindex_required,
        document_count=document_count,
        ready_document_count=ready_document_count,
        created_at=workspace.created_at,
        updated_at=workspace.updated_at,
    )


async def _fetch_doc_counts(db: DbSessionDep, workspace_id: UUID) -> tuple[int, int]:
    stmt = select(
        func.count(Document.id),
        func.count(Document.id).filter(Document.status == "ready"),
    ).where(Document.workspace_id == workspace_id)
    row = (await db.execute(stmt)).one()
    return int(row[0] or 0), int(row[1] or 0)


@router.get("", response_model=WorkspaceListResponse)
async def list_workspaces(
    db: DbSessionDep,
    principal: PrincipalDep,
) -> WorkspaceListResponse:
    owner_clause = (
        Workspace.owner_user_id == principal.user_id
        if principal.user_id is not None
        else Workspace.owner_session_id == principal.session_id
    )
    doc_counts = (
        select(
            Document.workspace_id.label("ws_id"),
            func.count(Document.id).label("doc_count"),
            func.count(Document.id).filter(Document.status == "ready").label("ready_count"),
        )
        .group_by(Document.workspace_id)
        .subquery()
    )
    stmt = (
        select(
            Workspace,
            func.coalesce(doc_counts.c.doc_count, 0),
            func.coalesce(doc_counts.c.ready_count, 0),
        )
        .outerjoin(doc_counts, doc_counts.c.ws_id == Workspace.id)
        .where(or_(Workspace.is_demo.is_(True), owner_clause))
        .order_by(Workspace.is_demo.desc(), Workspace.created_at.desc(), Workspace.id.desc())
    )
    rows = (await db.execute(stmt)).all()
    items = [
        _build_summary(ws, document_count=int(doc_c), ready_document_count=int(ready_c))
        for ws, doc_c, ready_c in rows
    ]
    return WorkspaceListResponse(items=items)


@router.post("", response_model=WorkspaceSummary, status_code=201)
async def create_workspace(
    payload: WorkspaceCreateRequest,
    db: DbSessionDep,
    principal: PrincipalDep,
    _csrf: CsrfCheckDep,
) -> WorkspaceSummary:
    name = _clean_workspace_name(payload.name)
    description = _clean_workspace_description(payload.description)
    now = datetime.now(UTC)
    workspace = Workspace(
        id=uuid4(),
        owner_user_id=principal.user_id,
        owner_session_id=None if principal.user_id is not None else principal.session_id,
        name=name,
        description=description,
        is_demo=False,
        embedding_profile_id=None,
        reindex_required=False,
        created_at=now,
        updated_at=now,
    )
    async with db.begin():
        db.add(workspace)

    return _build_summary(workspace, document_count=0, ready_document_count=0)


@router.patch("/{workspace_id}", response_model=WorkspaceSummary)
async def update_workspace(
    workspace_id: UUID,
    payload: WorkspaceUpdateRequest,
    db: DbSessionDep,
    principal: PrincipalDep,
    _csrf: CsrfCheckDep,
) -> WorkspaceSummary:
    workspace = await get_workspace_for_mutation(workspace_id, principal, db)
    changed = False
    if "name" in payload.model_fields_set:
        workspace.name = _clean_workspace_name(payload.name)
        changed = True
    if "description" in payload.model_fields_set:
        workspace.description = _clean_workspace_description(payload.description)
        changed = True
    if changed:
        workspace.updated_at = datetime.now(UTC)
        await db.commit()
        await db.refresh(workspace)

    doc_count, ready_count = await _fetch_doc_counts(db, workspace.id)
    return _build_summary(workspace, document_count=doc_count, ready_document_count=ready_count)


@router.delete("/{workspace_id}", response_model=WorkspaceDeleteResponse)
async def delete_workspace(
    workspace_id: UUID,
    db: DbSessionDep,
    storage: StorageDep,
    principal: PrincipalDep,
    job_runner: JobRunnerDep,
    _csrf: CsrfCheckDep,
) -> WorkspaceDeleteResponse:
    workspace = await get_workspace_for_mutation(workspace_id, principal, db)
    target_id = workspace.id
    if db.in_transaction():
        await db.rollback()

    now = datetime.now(UTC)
    async with db.begin():
        cancelled_job_ids = await request_cancel_workspace_jobs(db, workspace_id=target_id, now=now)
    for job_id in cancelled_job_ids:
        job_runner.signal_cancel(job_id)

    # Delete stored files BEFORE committing DB row deletion so transient storage failures
    # leave the DB row intact and cleanly retryable (delete_prefix is idempotent).
    await storage.delete_prefix(f"workspaces/{target_id}/")

    async with db.begin():
        # Delete conversations first to break PostgreSQL's diamond-FK cascade collision
        # between conversations->messages->message_citations (CASCADE) and
        # documents/chunks->message_citations (SET NULL).
        await db.execute(delete(Conversation).where(Conversation.workspace_id == target_id))
        result = await db.execute(
            delete(Workspace).where(Workspace.id == target_id, Workspace.is_demo.is_(False))
        )
        raw_rc = getattr(result, "rowcount", 0)
        if not raw_rc:
            msg = "Workspace not found."
            raise NotFoundError(msg)

    return WorkspaceDeleteResponse(deleted=True, workspace_id=target_id)


class SampleDocumentItem(BaseModel):
    id: UUID
    filename: str
    doc_type: str
    page_count: int
    status: str


class LoadSampleResponse(BaseModel):
    workspace_id: UUID
    cloned_documents: int
    cloned_document_count: int
    documents: list[SampleDocumentItem]
    skipped_documents: int
    cloned_pages: int
    cloned_assets: int
    cloned_chunks: int
    cloned_embeddings: int
    cloned_relations: int
    cloned_eval_datasets: int
    cloned_eval_cases: int
    reindex_required: bool


@router.post("/{workspace_id}/load-sample", response_model=LoadSampleResponse)
async def load_sample_documents(
    workspace_id: UUID,
    db: DbSessionDep,
    storage: StorageDep,
    principal: PrincipalDep,
    _csrf: CsrfCheckDep,
) -> LoadSampleResponse:
    from provena.demo.cloner import clone_demo_corpus_to_workspace  # noqa: PLC0415

    workspace = await get_workspace_for_mutation(workspace_id, principal, db)
    result = await clone_demo_corpus_to_workspace(db, storage, workspace)
    return LoadSampleResponse(
        workspace_id=result.workspace_id,
        cloned_documents=result.cloned_documents,
        cloned_document_count=result.cloned_document_count,
        documents=[
            SampleDocumentItem(
                id=d.id,
                filename=d.filename,
                doc_type=d.doc_type,
                page_count=d.page_count,
                status=d.status,
            )
            for d in result.documents
        ],
        skipped_documents=result.skipped_documents,
        cloned_pages=result.cloned_pages,
        cloned_assets=result.cloned_assets,
        cloned_chunks=result.cloned_chunks,
        cloned_embeddings=result.cloned_embeddings,
        cloned_relations=result.cloned_relations,
        cloned_eval_datasets=result.cloned_eval_datasets,
        cloned_eval_cases=result.cloned_eval_cases,
        reindex_required=result.reindex_required,
    )
