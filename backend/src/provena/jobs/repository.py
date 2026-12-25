from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import cast, func, or_, select, text, update
from sqlalchemy.dialects.postgresql import JSONB

from provena.core.errors import ErrorCode
from provena.core.logging import redact_text
from provena.db.models.document import Document, DocumentPage
from provena.db.models.ops import BackgroundJob

if TYPE_CHECKING:
    import asyncio
    from collections.abc import Sequence

    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

IngestMode = Literal["initial", "retry_failed_pages", "reindex_document"]

_DOCUMENT_JOB_TYPES: frozenset[str] = frozenset({"ingest_document", "continue_vision"})
_IN_FLIGHT_DOC_STATUSES: tuple[str, ...] = ("queued", "triage", "processing")
_MAX_ERROR_CHARS = 1000
_MIN_RETRY_DELAY_SECONDS = 0.05


class IngestDocumentPayload(BaseModel):
    """Strict payload schema for ``ingest_document`` jobs (zero secrets/tokens)."""

    model_config = ConfigDict(extra="ignore")

    document_id: UUID
    storage_key: str = Field(min_length=1, max_length=512)
    mode: IngestMode = "initial"
    owner_user_id: UUID | None = None
    owner_session_id: UUID | None = None


class ContinueVisionPayload(BaseModel):
    """Strict payload schema for ``continue_vision`` jobs (zero secrets/tokens)."""

    model_config = ConfigDict(extra="ignore")

    document_id: UUID
    storage_key: str = Field(min_length=1, max_length=512)
    max_pages: int | None = Field(default=None, ge=1, le=500)
    use_byok_override: bool = False
    owner_user_id: UUID | None = None
    owner_session_id: UUID | None = None


class ReindexWorkspacePayload(BaseModel):
    """Strict payload schema for ``reindex_workspace`` blue/green jobs."""

    model_config = ConfigDict(extra="ignore")

    workspace_id: UUID
    target_embedding_profile_id: UUID | None = None
    owner_user_id: UUID | None = None
    owner_session_id: UUID | None = None


class RunEvalPayload(BaseModel):
    """Strict payload schema for ``run_eval`` sequential checkpointed jobs."""

    model_config = ConfigDict(extra="ignore")

    run_id: UUID
    dataset_id: UUID
    workspace_id: UUID
    owner_user_id: UUID | None = None
    owner_session_id: UUID | None = None


@dataclass(frozen=True)
class ClaimedJob:
    """Immutable snapshot of a job leased via ``SELECT ... FOR UPDATE SKIP LOCKED``."""

    id: UUID
    job_type: str
    workspace_id: UUID | None
    target_id: UUID | None
    payload_json: dict[str, Any]
    status: str
    lease_owner: str
    lease_expires_at: datetime
    attempts: int
    max_attempts: int
    progress_json: dict[str, Any]


@dataclass(frozen=True)
class SweepResult:
    """Summary of expired-lease recovery sweep."""

    requeued_count: int
    failed_count: int
    total_swept: int


def _utc_now(now: datetime | None) -> datetime:
    if now is None:
        return datetime.now(UTC)
    if now.tzinfo is None:
        return now.replace(tzinfo=UTC)
    return now.astimezone(UTC)


def _scrub_error(message: str) -> str:
    return redact_text(message)[:_MAX_ERROR_CHARS]


def notify_job_wakeup(wakeup_event: asyncio.Event | None) -> None:
    """Wake the in-process runner strictly AFTER the enqueue DB transaction has committed."""
    if wakeup_event is not None:
        wakeup_event.set()


async def enqueue_job(  # noqa: PLR0913
    session: AsyncSession,
    *,
    job_type: str,
    workspace_id: UUID | None,
    target_id: UUID | None,
    payload_json: dict[str, Any],
    max_attempts: int = 3,
    next_run_at: datetime | None = None,
    now: datetime | None = None,
) -> BackgroundJob:
    """Insert a queued ``background_jobs`` row in the caller's transaction.

    Callers MUST commit the enclosing DB transaction before calling ``notify_job_wakeup``.
    """
    ts = _utc_now(now)
    job = BackgroundJob(
        id=uuid4(),
        job_type=job_type,
        workspace_id=workspace_id,
        target_id=target_id,
        payload_json=payload_json,
        status="queued",
        next_run_at=_utc_now(next_run_at) if next_run_at is not None else None,
        progress_json={},
        attempts=0,
        max_attempts=max_attempts,
        created_at=ts,
        updated_at=ts,
    )
    session.add(job)
    return job


async def _transition_dead_lettered_document(
    session: AsyncSession,
    *,
    job: BackgroundJob,
    error_code: str,
    error_message: str,
    ts: datetime,
) -> None:
    """Move an in-flight document to ``partial`` (if ready pages exist) or ``failed``."""
    if job.job_type not in _DOCUMENT_JOB_TYPES or job.target_id is None:
        return
    doc = await session.get(Document, job.target_id)
    if doc is None or doc.status not in _IN_FLIGHT_DOC_STATUSES:
        return

    ready_count = int(
        (
            await session.execute(
                select(func.count(DocumentPage.id)).where(
                    DocumentPage.document_id == doc.id,
                    DocumentPage.status == "ready",
                )
            )
        ).scalar_one()
        or 0
    )
    doc.status = "partial" if ready_count > 0 else "failed"
    doc.error_code = error_code
    doc.error_message = _scrub_error(error_message)
    doc.updated_at = ts


async def claim_next_job(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    lease_owner: str,
    lease_seconds: int,
    allowed_job_types: Sequence[str] | None = None,
    now: datetime | None = None,
) -> ClaimedJob | None:
    """Atomically claim one ready queued job strictly via ``SELECT ... FOR UPDATE SKIP LOCKED``."""
    ts = _utc_now(now)
    lease_until = ts + timedelta(seconds=lease_seconds)

    filters = [
        BackgroundJob.status == "queued",
        BackgroundJob.attempts < BackgroundJob.max_attempts,
        or_(BackgroundJob.next_run_at.is_(None), BackgroundJob.next_run_at <= ts),
    ]
    if allowed_job_types is not None:
        if not allowed_job_types:
            return None
        filters.append(BackgroundJob.job_type.in_(list(allowed_job_types)))

    stmt = (
        select(BackgroundJob)
        .where(*filters)
        .order_by(
            func.coalesce(BackgroundJob.next_run_at, BackgroundJob.created_at).asc(),
            BackgroundJob.created_at.asc(),
            BackgroundJob.id.asc(),
        )
        .limit(1)
        .with_for_update(skip_locked=True)
    )

    async with session_factory() as session, session.begin():
        job = (await session.execute(stmt)).scalar_one_or_none()
        if job is None:
            return None
        job.status = "running"
        job.lease_owner = lease_owner
        job.lease_expires_at = lease_until
        job.heartbeat_at = ts
        job.attempts = job.attempts + 1
        job.updated_at = ts
        await session.flush()
        return ClaimedJob(
            id=job.id,
            job_type=job.job_type,
            workspace_id=job.workspace_id,
            target_id=job.target_id,
            payload_json=dict(job.payload_json or {}),
            status=job.status,
            lease_owner=lease_owner,
            lease_expires_at=lease_until,
            attempts=job.attempts,
            max_attempts=job.max_attempts,
            progress_json=dict(job.progress_json or {}),
        )


async def get_next_delayed_job_delay_seconds(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    now: datetime | None = None,
) -> float | None:
    """Return wait seconds until the earliest delayed queued job, or ``None`` if queue is empty."""
    ts = _utc_now(now)
    async with session_factory() as session:
        next_at = (
            await session.execute(
                select(func.min(BackgroundJob.next_run_at)).where(
                    BackgroundJob.status == "queued",
                    BackgroundJob.attempts < BackgroundJob.max_attempts,
                    BackgroundJob.next_run_at.is_not(None),
                    BackgroundJob.next_run_at > ts,
                )
            )
        ).scalar_one_or_none()
    if next_at is None:
        return None
    delta = (_utc_now(next_at) - ts).total_seconds()
    return max(_MIN_RETRY_DELAY_SECONDS, delta)


async def renew_lease(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    job_id: UUID,
    lease_owner: str,
    lease_seconds: int,
    now: datetime | None = None,
) -> bool:
    """Extend lease and heartbeat strictly while owned and ``running``."""
    ts = _utc_now(now)
    lease_until = ts + timedelta(seconds=lease_seconds)
    async with session_factory() as session, session.begin():
        result = await session.execute(
            update(BackgroundJob)
            .where(
                BackgroundJob.id == job_id,
                BackgroundJob.status == "running",
                BackgroundJob.lease_owner == lease_owner,
            )
            .values(
                heartbeat_at=ts,
                lease_expires_at=lease_until,
                updated_at=ts,
            )
        )
        return int(getattr(result, "rowcount", 0) or 0) == 1


async def update_job_progress(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    job_id: UUID,
    lease_owner: str,
    progress_patch: dict[str, Any],
    now: datetime | None = None,
) -> None:
    """Merge progress keys into ``progress_json`` without clobbering ``cancel_requested``."""
    ts = _utc_now(now)
    # Never allow progress writers to overwrite cancel_requested.
    safe_patch = {k: v for k, v in progress_patch.items() if k != "cancel_requested"}
    if not safe_patch:
        return
    async with session_factory() as session, session.begin():
        merged = func.coalesce(BackgroundJob.progress_json, text("'{}'::jsonb")).op("||")(
            cast(safe_patch, JSONB())
        )
        await session.execute(
            update(BackgroundJob)
            .where(
                BackgroundJob.id == job_id,
                BackgroundJob.lease_owner == lease_owner,
            )
            .values(progress_json=merged, updated_at=ts)
        )


async def is_job_cancel_requested(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    job_id: UUID,
) -> bool:
    """Check whether a job has been cancelled or flagged for cooperative cancellation."""
    async with session_factory() as session:
        row = (
            await session.execute(
                select(
                    BackgroundJob.status,
                    BackgroundJob.progress_json["cancel_requested"].astext,
                ).where(BackgroundJob.id == job_id)
            )
        ).one_or_none()
    if row is None:
        return True
    status, cancel_flag = row
    return bool(status == "cancelled" or cancel_flag == "true")


async def request_cancel_document_jobs(
    session: AsyncSession,
    *,
    document_id: UUID,
    now: datetime | None = None,
) -> UUID | None:
    """Cooperatively cancel queued/running document jobs inside caller's transaction."""
    ts = _utc_now(now)
    rows = (
        (
            await session.execute(
                select(BackgroundJob)
                .where(
                    BackgroundJob.target_id == document_id,
                    BackgroundJob.job_type.in_(list(_DOCUMENT_JOB_TYPES)),
                    BackgroundJob.status.in_(("queued", "running")),
                )
                .order_by(BackgroundJob.created_at.desc())
                .with_for_update()
            )
        )
        .scalars()
        .all()
    )
    if not rows:
        return None
    for job in rows:
        merged = dict(job.progress_json or {})
        merged["cancel_requested"] = True
        job.progress_json = merged
        job.status = "cancelled"
        job.lease_owner = None
        job.lease_expires_at = None
        job.heartbeat_at = None
        job.next_run_at = None
        job.updated_at = ts
    await session.flush()
    return rows[0].id


async def request_cancel_workspace_jobs(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    now: datetime | None = None,
) -> list[UUID]:
    """Cooperatively cancel all queued/running jobs scoped to ``workspace_id``."""
    ts = _utc_now(now)
    rows = (
        (
            await session.execute(
                select(BackgroundJob)
                .where(
                    BackgroundJob.workspace_id == workspace_id,
                    BackgroundJob.status.in_(("queued", "running")),
                )
                .order_by(BackgroundJob.created_at.desc())
                .with_for_update()
            )
        )
        .scalars()
        .all()
    )
    if not rows:
        return []
    cancelled_ids: list[UUID] = []
    for job in rows:
        merged = dict(job.progress_json or {})
        merged["cancel_requested"] = True
        job.progress_json = merged
        job.status = "cancelled"
        job.lease_owner = None
        job.lease_expires_at = None
        job.heartbeat_at = None
        job.next_run_at = None
        job.updated_at = ts
        cancelled_ids.append(job.id)
    await session.flush()
    return cancelled_ids


async def request_cancel_eval_jobs(
    session: AsyncSession,
    *,
    run_id: UUID,
    now: datetime | None = None,
) -> tuple[UUID | None, bool]:
    """Cooperatively cancel queued/running ``run_eval`` jobs for ``run_id``.

    Queued jobs transition immediately to ``cancelled``. Running jobs keep
    ``status='running'`` with ``progress_json['cancel_requested'] = True`` so
    ``JobRunner`` finishes the current row checkpoint and transitions the job
    cleanly to ``cancelled`` via ``mark_job_cancelled``.

    Returns ``(primary_job_id, had_running_job)``.
    """
    ts = _utc_now(now)
    rows = (
        (
            await session.execute(
                select(BackgroundJob)
                .where(
                    BackgroundJob.target_id == run_id,
                    BackgroundJob.job_type == "run_eval",
                    BackgroundJob.status.in_(("queued", "running")),
                )
                .order_by(BackgroundJob.created_at.desc())
                .with_for_update()
            )
        )
        .scalars()
        .all()
    )
    if not rows:
        return None, False

    had_running = False
    for job in rows:
        merged = dict(job.progress_json or {})
        merged["cancel_requested"] = True
        job.progress_json = merged
        job.updated_at = ts
        if job.status == "running":
            had_running = True
        else:
            job.status = "cancelled"
            job.lease_owner = None
            job.lease_expires_at = None
            job.heartbeat_at = None
            job.next_run_at = None
    await session.flush()
    return rows[0].id, had_running


async def complete_job(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    job_id: UUID,
    lease_owner: str,
    final_progress: dict[str, Any] | None = None,
    now: datetime | None = None,
) -> bool:
    """Mark job ``succeeded`` strictly if still ``running`` and owned by ``lease_owner``."""
    ts = _utc_now(now)
    values: dict[str, Any] = {
        "status": "succeeded",
        "lease_owner": None,
        "lease_expires_at": None,
        "heartbeat_at": ts,
        "next_run_at": None,
        "last_error": None,
        "updated_at": ts,
    }
    if final_progress:
        safe_patch = {k: v for k, v in final_progress.items() if k != "cancel_requested"}
        if safe_patch:
            values["progress_json"] = func.coalesce(
                BackgroundJob.progress_json, text("'{}'::jsonb")
            ).op("||")(cast(safe_patch, JSONB()))

    async with session_factory() as session, session.begin():
        result = await session.execute(
            update(BackgroundJob)
            .where(
                BackgroundJob.id == job_id,
                BackgroundJob.status == "running",
                BackgroundJob.lease_owner == lease_owner,
            )
            .values(**values)
        )
        return int(getattr(result, "rowcount", 0) or 0) == 1


async def mark_job_cancelled(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    job_id: UUID,
    lease_owner: str | None = None,
    now: datetime | None = None,
) -> None:
    """Finalize job cancellation and clear active lease fields."""
    ts = _utc_now(now)
    filters = [BackgroundJob.id == job_id]
    if lease_owner is not None:
        filters.append(
            or_(BackgroundJob.lease_owner == lease_owner, BackgroundJob.lease_owner.is_(None))
        )
    async with session_factory() as session, session.begin():
        job = (await session.execute(select(BackgroundJob).where(*filters))).scalar_one_or_none()
        if job is None:
            return
        merged = dict(job.progress_json or {})
        merged["cancel_requested"] = True
        job.progress_json = merged
        job.status = "cancelled"
        job.lease_owner = None
        job.lease_expires_at = None
        job.heartbeat_at = None
        job.next_run_at = None
        job.updated_at = ts


async def fail_or_requeue_job(  # noqa: PLR0913
    session_factory: async_sessionmaker[AsyncSession],
    *,
    job_id: UUID,
    lease_owner: str,
    error_message: str,
    error_code: str = ErrorCode.INTERNAL_ERROR.value,
    retryable: bool = False,
    retry_delay_seconds: float = 30.0,
    now: datetime | None = None,
) -> str:
    """Transition a failed running job to delayed ``queued`` retry or terminal ``failed``."""
    ts = _utc_now(now)
    safe_error = _scrub_error(error_message)
    async with session_factory() as session, session.begin():
        job = (
            await session.execute(
                select(BackgroundJob)
                .where(
                    BackgroundJob.id == job_id,
                    BackgroundJob.status == "running",
                    BackgroundJob.lease_owner == lease_owner,
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        if job is None:
            existing = await session.get(BackgroundJob, job_id)
            return existing.status if existing is not None else "missing"

        job.lease_owner = None
        job.lease_expires_at = None
        job.heartbeat_at = None
        job.last_error = safe_error
        job.updated_at = ts

        if retryable and job.attempts < job.max_attempts:
            delay = max(_MIN_RETRY_DELAY_SECONDS, retry_delay_seconds)
            job.status = "queued"
            job.next_run_at = ts + timedelta(seconds=delay)
            return "queued"

        job.status = "failed"
        job.next_run_at = None
        await _transition_dead_lettered_document(
            session,
            job=job,
            error_code=error_code,
            error_message=safe_error,
            ts=ts,
        )
        return "failed"


async def sweep_expired_leases(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    now: datetime | None = None,
) -> SweepResult:
    """Recover expired ``running`` leases back to ``queued`` or dead-letter exhausted jobs."""
    ts = _utc_now(now)
    stmt = (
        select(BackgroundJob)
        .where(
            BackgroundJob.status == "running",
            BackgroundJob.lease_expires_at.is_not(None),
            BackgroundJob.lease_expires_at <= ts,
        )
        .with_for_update(skip_locked=True)
    )
    requeued = 0
    failed = 0
    async with session_factory() as session, session.begin():
        rows = (await session.execute(stmt)).scalars().all()
        for job in rows:
            prev_owner = job.lease_owner or "unknown"
            job.lease_owner = None
            job.lease_expires_at = None
            job.heartbeat_at = None
            job.updated_at = ts
            if job.attempts < job.max_attempts:
                job.status = "queued"
                job.next_run_at = None
                job.last_error = _scrub_error(
                    f"Lease expired for {prev_owner}; recovered for retry."
                )
                requeued += 1
            else:
                msg = f"Lease expired after {job.attempts}/{job.max_attempts} attempts."
                job.status = "failed"
                job.next_run_at = None
                job.last_error = _scrub_error(msg)
                await _transition_dead_lettered_document(
                    session,
                    job=job,
                    error_code=ErrorCode.INTERNAL_ERROR.value,
                    error_message=msg,
                    ts=ts,
                )
                failed += 1
    return SweepResult(requeued_count=requeued, failed_count=failed, total_swept=requeued + failed)


async def has_active_job_for_target(
    session: AsyncSession,
    *,
    target_id: UUID,
    job_types: Sequence[str] | None = None,
) -> bool:
    """Return True if a ``queued`` or ``running`` job already targets ``target_id``."""
    filters = [
        BackgroundJob.target_id == target_id,
        BackgroundJob.status.in_(("queued", "running")),
    ]
    if job_types is not None:
        filters.append(BackgroundJob.job_type.in_(list(job_types)))
    found = (
        await session.execute(select(BackgroundJob.id).where(*filters).limit(1))
    ).scalar_one_or_none()
    return found is not None
