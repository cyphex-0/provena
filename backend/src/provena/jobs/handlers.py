from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from provena.auth.service import Principal
from provena.db.models.workspace import Workspace
from provena.jobs.repository import (
    ClaimedJob,
    ContinueVisionPayload,
    IngestDocumentPayload,
    ReindexWorkspacePayload,
    RunEvalPayload,
)

if TYPE_CHECKING:
    import asyncio
    from uuid import UUID

    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from provena.core.config import Settings
    from provena.core.security import ByokKeyring
    from provena.providers.catalog import CatalogService
    from provena.providers.router import ModelRouter
    from provena.storage.base import ObjectStorage


@dataclass(frozen=True)
class JobExecutionContext:
    """Dependencies and cooperative controls injected into every job handler."""

    job: ClaimedJob
    session_factory: async_sessionmaker[AsyncSession]
    settings: Settings
    storage: ObjectStorage
    catalog: CatalogService
    keyring: ByokKeyring
    model_router: ModelRouter
    heavy_task_semaphore: asyncio.Semaphore
    cancel_event: asyncio.Event
    check_cancelled: Callable[[], Awaitable[bool]]
    report_progress: Callable[[dict[str, Any]], Awaitable[None]]


JobHandler = Callable[[JobExecutionContext], Awaitable[None]]


class JobHandlerRegistry:
    """Typed registry mapping ``background_jobs.job_type`` to async handler coroutines."""

    def __init__(self) -> None:
        self._handlers: dict[str, JobHandler] = {}

    def register(self, job_type: str, handler: JobHandler) -> None:
        self._handlers[job_type] = handler

    def get(self, job_type: str) -> JobHandler | None:
        return self._handlers.get(job_type)

    def registered_types(self) -> tuple[str, ...]:
        return tuple(self._handlers.keys())


async def resolve_job_owner_principal(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    workspace_id: UUID | None,
    fallback_user_id: UUID | None = None,
    fallback_session_id: UUID | None = None,
) -> Principal | None:
    """Resolve the workspace's live owner into a token-free ``Principal`` for BYOK/routing.

    Reading the current workspace row ensures anonymous-to-registered upgrades completed
    while a job sat queued automatically pick up the migrated ``user_id`` AAD.
    """
    owner_user_id: UUID | None = fallback_user_id
    owner_session_id: UUID | None = fallback_session_id

    if workspace_id is not None:
        async with session_factory() as session:
            ws = await session.get(Workspace, workspace_id)
            if ws is not None and not ws.is_demo:
                owner_user_id = ws.owner_user_id
                owner_session_id = ws.owner_session_id

    if owner_user_id is None and owner_session_id is None:
        return None

    now = datetime.now(UTC)
    synthetic_session_id = owner_session_id if owner_session_id is not None else owner_user_id
    assert synthetic_session_id is not None  # noqa: S101
    return Principal(
        session_id=synthetic_session_id,
        user_id=owner_user_id,
        email=None,
        is_anonymous=(owner_user_id is None),
        expires_at=now + timedelta(hours=1),
    )


async def _handle_ingest_document(ctx: JobExecutionContext) -> None:
    from provena.ingestion.pipeline import run_document_ingestion  # noqa: PLC0415

    payload = IngestDocumentPayload.model_validate(ctx.job.payload_json)
    await run_document_ingestion(ctx, payload)


async def _handle_continue_vision(ctx: JobExecutionContext) -> None:
    from provena.ingestion.pipeline import run_continue_vision  # noqa: PLC0415

    payload = ContinueVisionPayload.model_validate(ctx.job.payload_json)
    await run_continue_vision(ctx, payload)


async def _handle_reindex_workspace(ctx: JobExecutionContext) -> None:
    from provena.ingestion.pipeline import run_workspace_reindex  # noqa: PLC0415

    payload = ReindexWorkspacePayload.model_validate(ctx.job.payload_json)
    await run_workspace_reindex(ctx, payload)


async def _handle_run_eval(ctx: JobExecutionContext) -> None:
    from provena.evaluation.runner import run_eval_job  # noqa: PLC0415

    payload = RunEvalPayload.model_validate(ctx.job.payload_json)
    await run_eval_job(ctx, payload)


def build_default_handler_registry() -> JobHandlerRegistry:
    """Create the default handler registry wired to the P13/P18 job handlers."""
    registry = JobHandlerRegistry()
    registry.register("ingest_document", _handle_ingest_document)
    registry.register("continue_vision", _handle_continue_vision)
    registry.register("reindex_workspace", _handle_reindex_workspace)
    registry.register("run_eval", _handle_run_eval)
    return registry
