from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text

from provena.db.models.document import Document
from provena.db.models.identity import UserSession
from provena.db.models.ops import BackgroundJob
from provena.db.models.workspace import Workspace
from provena.db.session import create_session_factory
from provena.jobs.repository import (
    claim_next_job,
    complete_job,
    enqueue_job,
    fail_or_requeue_job,
    is_job_cancel_requested,
    renew_lease,
    request_cancel_document_jobs,
    sweep_expired_leases,
    update_job_progress,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncEngine

pytestmark = pytest.mark.integration


async def _truncate(engine: AsyncEngine) -> None:
    factory = create_session_factory(engine)
    async with factory() as session, session.begin():
        await session.execute(text("TRUNCATE TABLE workspaces, users, background_jobs CASCADE"))


async def _create_ws_and_doc(
    engine: AsyncEngine,
    *,
    doc_status: str = "processing",
) -> tuple[UUID, UUID]:
    factory = create_session_factory(engine)
    session_id = uuid4()
    ws_id = uuid4()
    doc_id = uuid4()
    now = datetime.now(UTC)
    async with factory() as session, session.begin():
        session.add(
            UserSession(
                id=session_id,
                user_id=None,
                session_token_hash=uuid4().hex + uuid4().hex,
                is_anonymous=True,
                expires_at=now + timedelta(hours=24),
            )
        )
        await session.flush()
        session.add(
            Workspace(
                id=ws_id,
                owner_user_id=None,
                owner_session_id=session_id,
                name="Job Test WS",
                is_demo=False,
                embedding_profile_id=None,
                reindex_required=False,
            )
        )
        await session.flush()
        session.add(
            Document(
                id=doc_id,
                workspace_id=ws_id,
                filename="job_test.pdf",
                sanitized_filename="job_test.pdf",
                content_sha256=uuid4().hex + uuid4().hex,
                mime_type="application/pdf",
                doc_type="digital",
                size_bytes=512,
                page_count=2,
                status=doc_status,
                tags=[],
                date_source="auto",
                original_storage_key=f"workspaces/{ws_id}/documents/{doc_id}/job_test.pdf",
            )
        )
    return ws_id, doc_id


async def test_concurrent_skip_locked_claimers_never_double_claim(
    db_engine: AsyncEngine,
) -> None:
    await _truncate(db_engine)
    factory = create_session_factory(db_engine)
    try:
        # 1 job: exactly one of two concurrent claimers wins.
        async with factory() as session, session.begin():
            single_job = await enqueue_job(
                session,
                job_type="ingest_document",
                workspace_id=None,
                target_id=uuid4(),
                payload_json={"document_id": str(uuid4()), "storage_key": "k/single.pdf"},
            )
        r1, r2 = await asyncio.gather(
            claim_next_job(factory, lease_owner="worker-a", lease_seconds=60),
            claim_next_job(factory, lease_owner="worker-b", lease_seconds=60),
        )
        winners = [r for r in (r1, r2) if r is not None]
        assert len(winners) == 1
        assert winners[0].id == single_job.id

        # 4 jobs: two claimers draining concurrently get disjoint sets covering all 4.
        expected_ids = set()
        async with factory() as session, session.begin():
            for idx in range(4):
                j = await enqueue_job(
                    session,
                    job_type="ingest_document",
                    workspace_id=None,
                    target_id=uuid4(),
                    payload_json={"document_id": str(uuid4()), "storage_key": f"k/{idx}.pdf"},
                )
                expected_ids.add(j.id)

        claimed_a: list = []
        claimed_b: list = []

        async def _drain(owner: str, bucket: list) -> None:
            while True:
                got = await claim_next_job(factory, lease_owner=owner, lease_seconds=60)
                if got is None:
                    break
                bucket.append(got.id)

        await asyncio.gather(_drain("worker-a", claimed_a), _drain("worker-b", claimed_b))
        assert set(claimed_a).isdisjoint(set(claimed_b))
        assert set(claimed_a) | set(claimed_b) == expected_ids
    finally:
        await _truncate(db_engine)


async def test_sweep_expired_leases_requeues_and_dead_letters_document(
    db_engine: AsyncEngine,
) -> None:
    await _truncate(db_engine)
    factory = create_session_factory(db_engine)
    try:
        ws_id, doc_id = await _create_ws_and_doc(db_engine, doc_status="processing")
        now = datetime.now(UTC)

        async with factory() as session, session.begin():
            recoverable = await enqueue_job(
                session,
                job_type="ingest_document",
                workspace_id=ws_id,
                target_id=uuid4(),
                payload_json={"document_id": str(uuid4()), "storage_key": "k/rec.pdf"},
                max_attempts=3,
            )
            exhausted = await enqueue_job(
                session,
                job_type="ingest_document",
                workspace_id=ws_id,
                target_id=doc_id,
                payload_json={"document_id": str(doc_id), "storage_key": "k/dead.pdf"},
                max_attempts=2,
            )
            recoverable.status = "running"
            recoverable.lease_owner = "crashed-1"
            recoverable.attempts = 1
            recoverable.lease_expires_at = now - timedelta(seconds=10)

            exhausted.status = "running"
            exhausted.lease_owner = "crashed-2"
            exhausted.attempts = 2
            exhausted.lease_expires_at = now - timedelta(seconds=10)

        sweep = await sweep_expired_leases(factory, now=now)
        assert sweep.requeued_count == 1
        assert sweep.failed_count == 1
        assert sweep.total_swept == 2

        async with factory() as session:
            rec_row = await session.get(BackgroundJob, recoverable.id)
            dead_row = await session.get(BackgroundJob, exhausted.id)
            doc_row = await session.get(Document, doc_id)
            assert rec_row is not None
            assert rec_row.status == "queued"
            assert rec_row.lease_owner is None
            assert dead_row is not None
            assert dead_row.status == "failed"
            assert dead_row.lease_owner is None
            assert doc_row is not None
            assert doc_row.status == "failed"
            assert doc_row.error_code == "INTERNAL_ERROR"
    finally:
        await _truncate(db_engine)


async def test_heartbeat_renewal_progress_merge_cancel_and_no_overwrite(
    db_engine: AsyncEngine,
) -> None:
    await _truncate(db_engine)
    factory = create_session_factory(db_engine)
    try:
        ws_id, doc_id = await _create_ws_and_doc(db_engine, doc_status="processing")
        now = datetime.now(UTC)

        async with factory() as session, session.begin():
            job = await enqueue_job(
                session,
                job_type="ingest_document",
                workspace_id=ws_id,
                target_id=doc_id,
                payload_json={"document_id": str(doc_id), "storage_key": "k/run.pdf"},
            )

        claimed = await claim_next_job(factory, lease_owner="w1", lease_seconds=60, now=now)
        assert claimed is not None
        assert claimed.id == job.id

        # Lease renewal succeeds for owner and rejects wrong owner.
        assert await renew_lease(
            factory,
            job_id=job.id,
            lease_owner="w1",
            lease_seconds=120,
            now=now + timedelta(seconds=10),
        )
        assert not await renew_lease(
            factory,
            job_id=job.id,
            lease_owner="other-worker",
            lease_seconds=120,
            now=now + timedelta(seconds=10),
        )

        await update_job_progress(
            factory,
            job_id=job.id,
            lease_owner="w1",
            progress_patch={"stage": "vision", "ready_pages": 5},
        )
        assert not await is_job_cancel_requested(factory, job_id=job.id)

        async with factory() as session, session.begin():
            cancelled_id = await request_cancel_document_jobs(session, document_id=doc_id)
        assert cancelled_id == job.id
        assert await is_job_cancel_requested(factory, job_id=job.id)

        # Updating progress after cancel preserves cancel_requested and refuses overwrite.
        await update_job_progress(
            factory,
            job_id=job.id,
            lease_owner="w1",
            progress_patch={"stage": "done"},
        )
        overwrote = await complete_job(factory, job_id=job.id, lease_owner="w1")
        assert overwrote is False

        async with factory() as session:
            row = await session.get(BackgroundJob, job.id)
            assert row is not None
            assert row.status == "cancelled"
            assert row.progress_json.get("cancel_requested") is True

        # Non-retryable failure on a new job marks document failed out of processing.
        async with factory() as session, session.begin():
            job2 = await enqueue_job(
                session,
                job_type="ingest_document",
                workspace_id=ws_id,
                target_id=doc_id,
                payload_json={"document_id": str(doc_id), "storage_key": "k/fail.pdf"},
            )
        claimed2 = await claim_next_job(factory, lease_owner="w2", lease_seconds=60, now=now)
        assert claimed2 is not None
        assert claimed2.id == job2.id
        final_status = await fail_or_requeue_job(
            factory,
            job_id=job2.id,
            lease_owner="w2",
            error_message="Bad PDF sk-secret-1234567890abcdef",
            retryable=False,
        )
        assert final_status == "failed"
        async with factory() as session:
            doc2 = await session.get(Document, doc_id)
            j2 = await session.get(BackgroundJob, job2.id)
            assert doc2 is not None
            assert doc2.status == "failed"
            assert j2 is not None
            assert "sk-secret-" not in (j2.last_error or "")
    finally:
        await _truncate(db_engine)
