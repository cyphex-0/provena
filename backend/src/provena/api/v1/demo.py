from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Request
from pydantic import BaseModel
from sqlalchemy import select

from provena.api.deps import (
    CatalogServiceDep,
    DbSessionDep,
    DemoGuardDep,
    OptionalPrincipalDep,
    SettingsDep,
)
from provena.core.errors import NotFoundError
from provena.db.models.document import Document
from provena.db.models.workspace import Workspace
from provena.demo.guard import get_daily_quota_snapshot, list_starter_prompt_summaries

router = APIRouter(prefix="/demo", tags=["demo"])


class DemoDocumentSummary(BaseModel):
    filename: str
    doc_type: str
    document_year: int | None
    page_count: int


class DemoStarterPrompt(BaseModel):
    id: str
    badge_type: str
    title: str
    prompt: str
    is_cached: bool


class DemoRateLimitSnapshot(BaseModel):
    remaining_session: int | None
    remaining_global_daily: int
    resets_at: datetime


class DemoOverviewResponse(BaseModel):
    workspace_id: UUID
    workspace_name: str
    demo_corpus_hash: str | None
    document_count: int
    documents: list[DemoDocumentSummary]
    starter_prompts: list[DemoStarterPrompt]
    rate_limit_snapshot: DemoRateLimitSnapshot
    turnstile_mode: Literal["off", "optional"]
    privacy_notice: str


@router.get("", response_model=DemoOverviewResponse)
async def get_demo_overview(  # noqa: PLR0913, PLR0917 — FastAPI DI parameters
    request: Request,
    db: DbSessionDep,
    settings: SettingsDep,
    catalog_service: CatalogServiceDep,
    demo_guard: DemoGuardDep,
    principal: OptionalPrincipalDep,
) -> DemoOverviewResponse:
    """Return canonical Demo Workspace overview, dynamic document count, and starter prompts."""
    workspace = await db.scalar(select(Workspace).where(Workspace.is_demo.is_(True)))
    if workspace is None:
        msg = "Canonical Demo Workspace has not been seeded yet."
        raise NotFoundError(msg)

    workspace_id = workspace.id
    workspace_name = workspace.name
    demo_corpus_hash = workspace.demo_corpus_hash

    docs = (
        await db.scalars(
            select(Document)
            .where(Document.workspace_id == workspace_id, Document.status == "ready")
            .order_by(Document.document_year.asc().nulls_last(), Document.filename.asc())
        )
    ).all()
    document_summaries = [
        DemoDocumentSummary(
            filename=doc.filename,
            doc_type=doc.doc_type,
            document_year=doc.document_year,
            page_count=doc.page_count,
        )
        for doc in docs
    ]

    starters_raw = (
        await list_starter_prompt_summaries(db, demo_corpus_hash=demo_corpus_hash)
        if demo_corpus_hash
        else []
    )
    starter_prompts = [
        DemoStarterPrompt(
            id=item.id,
            badge_type=item.badge_type,
            title=item.title,
            prompt=item.prompt,
            is_cached=item.is_cached,
        )
        for item in starters_raw
    ]

    if db.in_transaction():
        await db.rollback()

    remaining_session: int | None = None
    if principal is not None:
        remaining_session, _rem_ip, _rl_reset = await demo_guard.rate_limiter.snapshot(
            str(principal.session_id),
            None,
        )

    daily = await get_daily_quota_snapshot(
        request.app.state.session_factory,
        max_queries=settings.DEMO_GLOBAL_DAILY_QUERIES,
        max_tokens=settings.DEMO_GLOBAL_DAILY_TOKENS,
    )

    notices = catalog_service.privacy_notices()
    privacy_notice = (
        " ".join(notices)
        if notices
        else "Free-tier providers may log prompts for abuse monitoring."
    )

    return DemoOverviewResponse(
        workspace_id=workspace_id,
        workspace_name=workspace_name,
        demo_corpus_hash=demo_corpus_hash,
        document_count=len(document_summaries),
        documents=document_summaries,
        starter_prompts=starter_prompts,
        rate_limit_snapshot=DemoRateLimitSnapshot(
            remaining_session=remaining_session,
            remaining_global_daily=daily.remaining_queries,
            resets_at=daily.resets_at,
        ),
        turnstile_mode=settings.TURNSTILE_MODE,
        privacy_notice=privacy_notice,
    )
