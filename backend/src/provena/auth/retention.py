from __future__ import annotations

import argparse
import asyncio
import json
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import structlog
from sqlalchemy import delete, func, or_, select

from provena.core.config import load_settings
from provena.core.logging import configure_logging, register_env_secrets
from provena.db.models.chat import Conversation
from provena.db.models.identity import UserSession
from provena.db.models.ops import DemoRateLimitBucket, DemoResponseCache
from provena.db.models.workspace import Workspace
from provena.db.session import create_db_engine_from_settings, create_session_factory
from provena.jobs.repository import request_cancel_workspace_jobs
from provena.storage.base import ObjectStorage, create_object_storage

if TYPE_CHECKING:
    from uuid import UUID

    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

logger = structlog.get_logger("provena.auth.retention")

_DEFAULT_LIMIT = 500


@dataclass(frozen=True)
class RetentionCleanupResult:
    """Summary returned by ``cleanup_expired_anonymous_sessions``."""

    candidate_sessions: int
    deleted_sessions: int
    deleted_workspaces: int
    failed_sessions: int
    pruned_rate_limit_buckets: int
    pruned_response_cache_rows: int
    dry_run: bool


def _utc_now(now: datetime | None) -> datetime:
    if now is None:
        return datetime.now(UTC)
    if now.tzinfo is None:
        return now.replace(tzinfo=UTC)
    return now.astimezone(UTC)


async def _delete_single_session_tx(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    sess_id: UUID,
    cleaned_ws_ids: set[UUID],
    ts: datetime,
    cutoff: datetime,
) -> tuple[bool, int]:
    """Delete one expired anonymous session after storage prefixes succeeded."""
    async with session_factory() as db, db.begin():
        sess = (
            await db.execute(
                select(UserSession)
                .where(
                    UserSession.id == sess_id,
                    UserSession.is_anonymous.is_(True),
                    UserSession.user_id.is_(None),
                    UserSession.expires_at <= ts,
                    UserSession.last_seen_at <= cutoff,
                )
                .with_for_update(skip_locked=True)
            )
        ).scalar_one_or_none()
        if sess is None:
            return False, 0

        current_ws_ids = list(
            (
                await db.execute(
                    select(Workspace.id).where(
                        Workspace.owner_session_id == sess_id,
                        Workspace.is_demo.is_(False),
                    )
                )
            )
            .scalars()
            .all()
        )
        # Guard against a workspace created concurrently after storage cleanup finished.
        if not set(current_ws_ids).issubset(cleaned_ws_ids):
            logger.warning("retention_cleanup_skipped_new_workspace", session_id=str(sess_id))
            return False, 0

        for ws_id in current_ws_ids:
            await request_cancel_workspace_jobs(db, workspace_id=ws_id, now=ts)

        # Delete conversations FIRST to break PostgreSQL's diamond-FK cascade collision
        # between conversations->messages->message_citations (CASCADE) and
        # documents/chunks->message_citations (SET NULL).
        if current_ws_ids:
            await db.execute(
                delete(Conversation).where(
                    or_(
                        Conversation.owner_session_id == sess_id,
                        Conversation.workspace_id.in_(current_ws_ids),
                    )
                )
            )
            await db.execute(
                delete(Workspace).where(
                    Workspace.id.in_(current_ws_ids),
                    Workspace.is_demo.is_(False),
                )
            )
        else:
            await db.execute(delete(Conversation).where(Conversation.owner_session_id == sess_id))

        await db.execute(
            delete(UserSession).where(
                UserSession.id == sess_id,
                UserSession.is_anonymous.is_(True),
                UserSession.user_id.is_(None),
            )
        )
        return True, len(current_ws_ids)


async def _prune_expired_demo_tables(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    ts: datetime,
    dry_run: bool,
) -> tuple[int, int]:
    async with session_factory() as db:
        if dry_run:
            rl_cnt = int(
                (
                    await db.scalar(
                        select(func.count())
                        .select_from(DemoRateLimitBucket)
                        .where(DemoRateLimitBucket.expires_at <= ts)
                    )
                )
                or 0
            )
            cache_cnt = int(
                (
                    await db.scalar(
                        select(func.count())
                        .select_from(DemoResponseCache)
                        .where(DemoResponseCache.expires_at <= ts)
                    )
                )
                or 0
            )
            return rl_cnt, cache_cnt

    async with session_factory() as db, db.begin():
        rl_res = await db.execute(
            delete(DemoRateLimitBucket).where(DemoRateLimitBucket.expires_at <= ts)
        )
        cache_res = await db.execute(
            delete(DemoResponseCache).where(DemoResponseCache.expires_at <= ts)
        )
        return (
            int(getattr(rl_res, "rowcount", 0) or 0),
            int(getattr(cache_res, "rowcount", 0) or 0),
        )


async def cleanup_expired_anonymous_sessions(  # noqa: PLR0913
    session_factory: async_sessionmaker[AsyncSession],
    storage: ObjectStorage,
    *,
    retention_days: int,
    limit: int = _DEFAULT_LIMIT,
    now: datetime | None = None,
    dry_run: bool = False,
    prune_expired_demo_buckets: bool = False,
) -> RetentionCleanupResult:
    """Explicit zero-polling retention cleanup deleting storage prefixes strictly before DB rows.

    Never deletes canonical Demo workspaces or registered-user sessions/workspaces.
    """
    if isinstance(retention_days, bool) or retention_days < 0:
        msg = "retention_days must be a non-negative integer."
        raise ValueError(msg)
    if isinstance(limit, bool) or limit < 1:
        msg = "limit must be a positive integer."
        raise ValueError(msg)

    ts = _utc_now(now)
    cutoff = ts - timedelta(days=retention_days)

    async with session_factory() as db:
        candidate_ids = list(
            (
                await db.execute(
                    select(UserSession.id)
                    .where(
                        UserSession.is_anonymous.is_(True),
                        UserSession.user_id.is_(None),
                        UserSession.expires_at <= ts,
                        UserSession.last_seen_at <= cutoff,
                    )
                    .order_by(UserSession.last_seen_at.asc(), UserSession.id.asc())
                    .limit(limit)
                )
            )
            .scalars()
            .all()
        )

    deleted_sessions = 0
    deleted_workspaces = 0
    failed_sessions = 0

    for sess_id in candidate_ids:
        async with session_factory() as db:
            owned_ws_ids = list(
                (
                    await db.execute(
                        select(Workspace.id).where(
                            Workspace.owner_session_id == sess_id,
                            Workspace.is_demo.is_(False),
                        )
                    )
                )
                .scalars()
                .all()
            )
        if dry_run:
            deleted_workspaces += 0
            continue

        storage_failed = False
        cleaned_ws_ids: set[UUID] = set()
        for ws_id in owned_ws_ids:
            prefix = f"workspaces/{ws_id}/"
            try:
                await storage.delete_prefix(prefix)
            except Exception:  # noqa: BLE001 — keep DB row intact for retry on storage outage
                logger.warning(
                    "retention_storage_cleanup_failed",
                    session_id=str(sess_id),
                    workspace_id=str(ws_id),
                )
                storage_failed = True
                break
            cleaned_ws_ids.add(ws_id)

        if storage_failed:
            failed_sessions += 1
            continue

        deleted, ws_count = await _delete_single_session_tx(
            session_factory,
            sess_id=sess_id,
            cleaned_ws_ids=cleaned_ws_ids,
            ts=ts,
            cutoff=cutoff,
        )
        if deleted:
            deleted_sessions += 1
            deleted_workspaces += ws_count

    pruned_rl = 0
    pruned_cache = 0
    if prune_expired_demo_buckets:
        pruned_rl, pruned_cache = await _prune_expired_demo_tables(
            session_factory, ts=ts, dry_run=dry_run
        )

    result = RetentionCleanupResult(
        candidate_sessions=len(candidate_ids),
        deleted_sessions=deleted_sessions,
        deleted_workspaces=deleted_workspaces,
        failed_sessions=failed_sessions,
        pruned_rate_limit_buckets=pruned_rl,
        pruned_response_cache_rows=pruned_cache,
        dry_run=dry_run,
    )
    logger.info("retention_cleanup_complete", **asdict(result))
    return result


def build_cli_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Explicit zero-polling cleanup CLI for expired anonymous Provena sessions "
            "(deletes object storage prefixes strictly before DB rows)."
        )
    )
    parser.add_argument(
        "--retention-days",
        type=int,
        default=None,
        help="Override ANON_SESSION_RETENTION_DAYS.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=_DEFAULT_LIMIT,
        help=f"Maximum anonymous sessions to inspect per run (default: {_DEFAULT_LIMIT}).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Report eligible counts without deleting files or DB rows.",
    )
    parser.add_argument(
        "--prune-expired-demo-buckets",
        action="store_true",
        help="Also delete expired demo_rate_limit_buckets and demo_response_cache rows.",
    )
    return parser


async def _run_cli(args: argparse.Namespace) -> int:
    settings = load_settings()
    configure_logging()
    register_env_secrets(settings)

    retention_days = (
        args.retention_days
        if args.retention_days is not None
        else settings.ANON_SESSION_RETENTION_DAYS
    )
    engine = create_db_engine_from_settings(settings)
    session_factory = create_session_factory(engine)
    storage = create_object_storage(settings)
    try:
        result = await cleanup_expired_anonymous_sessions(
            session_factory,
            storage,
            retention_days=retention_days,
            limit=args.limit,
            dry_run=args.dry_run,
            prune_expired_demo_buckets=args.prune_expired_demo_buckets,
        )
    finally:
        await engine.dispose()
    print(json.dumps(asdict(result), sort_keys=True))  # noqa: T201 — intentional CLI output
    return 1 if result.failed_sessions > 0 else 0


def main(argv: list[str] | None = None) -> int:
    parser = build_cli_parser()
    args = parser.parse_args(argv)
    return asyncio.run(_run_cli(args))


if __name__ == "__main__":
    raise SystemExit(main())
