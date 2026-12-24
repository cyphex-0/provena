from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest

from provena.core.config import Settings
from provena.core.errors import AllProvidersRateLimitedError
from provena.jobs.handlers import JobExecutionContext, JobHandlerRegistry
from provena.jobs.repository import ClaimedJob, SweepResult
from provena.jobs.runner import JobRunner, build_cli_parser
from tests.unit.test_config import _base_env

pytestmark = pytest.mark.unit


def _make_settings(**overrides: Any) -> Settings:
    env = _base_env()
    env.update(overrides)
    return Settings(**env)


def _make_job(job_type: str = "ingest_document", *, attempts: int = 1) -> ClaimedJob:
    now = datetime.now(UTC)
    return ClaimedJob(
        id=uuid4(),
        job_type=job_type,
        workspace_id=uuid4(),
        target_id=uuid4(),
        payload_json={"document_id": str(uuid4()), "storage_key": "workspaces/x/doc.pdf"},
        status="running",
        lease_owner="test-worker",
        lease_expires_at=now + timedelta(seconds=120),
        attempts=attempts,
        max_attempts=3,
        progress_json={},
    )


async def test_idle_zero_polling_makes_zero_db_queries_while_queue_is_empty() -> None:
    settings = _make_settings(JOB_HEARTBEAT_SECONDS=10, JOB_LEASE_SECONDS=60)
    wakeup = asyncio.Event()
    registry = JobHandlerRegistry()
    claim_calls = 0
    delay_calls = 0

    async def fake_claim(*_args: Any, **_kwargs: Any) -> ClaimedJob | None:
        nonlocal claim_calls
        claim_calls += 1
        return None

    async def fake_delay(*_args: Any, **_kwargs: Any) -> float | None:
        nonlocal delay_calls
        delay_calls += 1
        return None

    async def fake_sweep(*_args: Any, **_kwargs: Any) -> SweepResult:
        return SweepResult(requeued_count=0, failed_count=0, total_swept=0)

    runner = JobRunner(
        session_factory=object(),  # type: ignore[arg-type]
        settings=settings,
        handlers=registry,
        storage=object(),  # type: ignore[arg-type]
        catalog=object(),  # type: ignore[arg-type]
        keyring=object(),  # type: ignore[arg-type]
        model_router=object(),  # type: ignore[arg-type]
        heavy_task_semaphore=asyncio.Semaphore(1),
        wakeup_event=wakeup,
        mode="inprocess_db",
    )

    with (
        patch("provena.jobs.runner.sweep_expired_leases", side_effect=fake_sweep),
        patch("provena.jobs.runner.claim_next_job", side_effect=fake_claim),
        patch("provena.jobs.runner.get_next_delayed_job_delay_seconds", side_effect=fake_delay),
    ):
        task = asyncio.create_task(runner.run_forever())
        await asyncio.sleep(0.25)
        assert claim_calls == 1
        assert delay_calls == 1

        # Wait longer while idle: must make ZERO additional DB queries.
        await asyncio.sleep(0.25)
        assert claim_calls == 1
        assert delay_calls == 1

        runner.request_stop()
        await asyncio.wait_for(task, timeout=2.0)


async def test_lost_wakeup_race_enqueue_during_drain_is_never_stranded() -> None:
    settings = _make_settings(JOB_HEARTBEAT_SECONDS=10, JOB_LEASE_SECONDS=60)
    wakeup = asyncio.Event()
    registry = JobHandlerRegistry()
    processed_ids: list[str] = []

    async def handle_ingest(ctx: JobExecutionContext) -> None:
        processed_ids.append(str(ctx.job.id))

    registry.register("ingest_document", handle_ingest)

    job = _make_job()
    claim_count = 0
    done_event = asyncio.Event()

    async def fake_claim(*_args: Any, **_kwargs: Any) -> ClaimedJob | None:
        nonlocal claim_count
        claim_count += 1
        if claim_count == 1:
            # Simulate concurrent producer committing and calling event.set() mid-drain!
            wakeup.set()
            return None
        if claim_count == 2:
            return job
        return None

    async def fake_complete(*_args: Any, **_kwargs: Any) -> bool:
        done_event.set()
        return True

    async def fake_sweep(*_args: Any, **_kwargs: Any) -> SweepResult:
        return SweepResult(0, 0, 0)

    async def fake_delay(*_args: Any, **_kwargs: Any) -> float | None:
        return None

    runner = JobRunner(
        session_factory=object(),  # type: ignore[arg-type]
        settings=settings,
        handlers=registry,
        storage=object(),  # type: ignore[arg-type]
        catalog=object(),  # type: ignore[arg-type]
        keyring=object(),  # type: ignore[arg-type]
        model_router=object(),  # type: ignore[arg-type]
        heavy_task_semaphore=asyncio.Semaphore(1),
        wakeup_event=wakeup,
        mode="inprocess_db",
    )

    with (
        patch("provena.jobs.runner.sweep_expired_leases", side_effect=fake_sweep),
        patch("provena.jobs.runner.claim_next_job", side_effect=fake_claim),
        patch("provena.jobs.runner.get_next_delayed_job_delay_seconds", side_effect=fake_delay),
        patch("provena.jobs.runner.complete_job", side_effect=fake_complete),
        patch("provena.jobs.runner.renew_lease", new=AsyncMock(return_value=True)),
        patch("provena.jobs.runner.is_job_cancel_requested", new=AsyncMock(return_value=False)),
    ):
        task = asyncio.create_task(runner.run_forever())
        await asyncio.wait_for(done_event.wait(), timeout=2.0)
        assert processed_ids == [str(job.id)]
        runner.request_stop()
        await asyncio.wait_for(task, timeout=2.0)


async def test_delayed_retry_wakes_after_timeout_without_external_event() -> None:
    settings = _make_settings(JOB_HEARTBEAT_SECONDS=10, JOB_LEASE_SECONDS=60)
    wakeup = asyncio.Event()
    registry = JobHandlerRegistry()
    ran = asyncio.Event()

    async def handle_ingest(_ctx: JobExecutionContext) -> None:
        ran.set()

    registry.register("ingest_document", handle_ingest)

    job = _make_job()
    claim_count = 0
    delay_count = 0

    async def fake_claim(*_args: Any, **_kwargs: Any) -> ClaimedJob | None:
        nonlocal claim_count
        claim_count += 1
        return job if claim_count == 2 else None

    async def fake_delay(*_args: Any, **_kwargs: Any) -> float | None:
        nonlocal delay_count
        delay_count += 1
        return 0.08 if delay_count == 1 else None

    runner = JobRunner(
        session_factory=object(),  # type: ignore[arg-type]
        settings=settings,
        handlers=registry,
        storage=object(),  # type: ignore[arg-type]
        catalog=object(),  # type: ignore[arg-type]
        keyring=object(),  # type: ignore[arg-type]
        model_router=object(),  # type: ignore[arg-type]
        heavy_task_semaphore=asyncio.Semaphore(1),
        wakeup_event=wakeup,
        mode="inprocess_db",
    )

    with (
        patch(
            "provena.jobs.runner.sweep_expired_leases",
            new=AsyncMock(return_value=SweepResult(0, 0, 0)),
        ),
        patch("provena.jobs.runner.claim_next_job", side_effect=fake_claim),
        patch("provena.jobs.runner.get_next_delayed_job_delay_seconds", side_effect=fake_delay),
        patch("provena.jobs.runner.complete_job", new=AsyncMock(return_value=True)),
        patch("provena.jobs.runner.renew_lease", new=AsyncMock(return_value=True)),
        patch("provena.jobs.runner.is_job_cancel_requested", new=AsyncMock(return_value=False)),
    ):
        task = asyncio.create_task(runner.run_forever())
        await asyncio.wait_for(ran.wait(), timeout=2.0)
        runner.request_stop()
        await asyncio.wait_for(task, timeout=2.0)


async def test_startup_sweeper_retries_transient_db_errors_and_wakes_on_requeue() -> None:
    settings = _make_settings()
    wakeup = asyncio.Event()
    attempts = 0

    async def flaky_sweep(*_args: Any, **_kwargs: Any) -> SweepResult:
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            msg = "Neon compute waking up"
            raise OSError(msg)
        return SweepResult(requeued_count=2, failed_count=0, total_swept=2)

    runner = JobRunner(
        session_factory=object(),  # type: ignore[arg-type]
        settings=settings,
        handlers=JobHandlerRegistry(),
        storage=object(),  # type: ignore[arg-type]
        catalog=object(),  # type: ignore[arg-type]
        keyring=object(),  # type: ignore[arg-type]
        model_router=object(),  # type: ignore[arg-type]
        heavy_task_semaphore=asyncio.Semaphore(1),
        wakeup_event=wakeup,
        mode="inprocess_db",
        sweep_max_retries=4,
        sweep_initial_backoff_seconds=0.01,
    )

    with patch("provena.jobs.runner.sweep_expired_leases", side_effect=flaky_sweep):
        result = await runner.run_startup_sweep()

    assert attempts == 3
    assert result.requeued_count == 2
    assert wakeup.is_set()


async def test_retryable_rate_limit_error_schedules_delayed_retry() -> None:
    settings = _make_settings(JOB_HEARTBEAT_SECONDS=10, JOB_LEASE_SECONDS=60)
    registry = JobHandlerRegistry()
    job = _make_job()
    recorded_kwargs: dict[str, Any] = {}

    async def handle_rate_limited(_ctx: JobExecutionContext) -> None:
        raise AllProvidersRateLimitedError(retry_after_seconds=17)

    registry.register("ingest_document", handle_rate_limited)

    async def fake_fail(*_args: Any, **kwargs: Any) -> str:
        recorded_kwargs.update(kwargs)
        return "queued"

    claim_once = True

    async def fake_claim(*_args: Any, **_kwargs: Any) -> ClaimedJob | None:
        nonlocal claim_once
        if claim_once:
            claim_once = False
            return job
        return None

    runner = JobRunner(
        session_factory=object(),  # type: ignore[arg-type]
        settings=settings,
        handlers=registry,
        storage=object(),  # type: ignore[arg-type]
        catalog=object(),  # type: ignore[arg-type]
        keyring=object(),  # type: ignore[arg-type]
        model_router=object(),  # type: ignore[arg-type]
        heavy_task_semaphore=asyncio.Semaphore(1),
        mode="inprocess_db",
    )

    with (
        patch("provena.jobs.runner.claim_next_job", side_effect=fake_claim),
        patch(
            "provena.jobs.runner.get_next_delayed_job_delay_seconds",
            new=AsyncMock(return_value=17.0),
        ),
        patch("provena.jobs.runner.fail_or_requeue_job", side_effect=fake_fail),
        patch("provena.jobs.runner.renew_lease", new=AsyncMock(return_value=True)),
        patch("provena.jobs.runner.is_job_cancel_requested", new=AsyncMock(return_value=False)),
    ):
        next_delay = await runner.drain_once()

    assert next_delay == 17.0
    assert recorded_kwargs["retryable"] is True
    assert recorded_kwargs["retry_delay_seconds"] == 17.0


async def test_inprocess_mode_executes_jobs_sequentially_max_concurrency_one() -> None:
    settings = _make_settings(JOB_HEARTBEAT_SECONDS=10, JOB_LEASE_SECONDS=60)
    registry = JobHandlerRegistry()
    active = 0
    max_active = 0
    jobs = [_make_job(), _make_job()]

    async def handle_ingest(_ctx: JobExecutionContext) -> None:
        nonlocal active, max_active
        active += 1
        max_active = max(max_active, active)
        await asyncio.sleep(0.03)
        active -= 1

    registry.register("ingest_document", handle_ingest)

    async def fake_claim(*_args: Any, **_kwargs: Any) -> ClaimedJob | None:
        return jobs.pop(0) if jobs else None

    runner = JobRunner(
        session_factory=object(),  # type: ignore[arg-type]
        settings=settings,
        handlers=registry,
        storage=object(),  # type: ignore[arg-type]
        catalog=object(),  # type: ignore[arg-type]
        keyring=object(),  # type: ignore[arg-type]
        model_router=object(),  # type: ignore[arg-type]
        heavy_task_semaphore=asyncio.Semaphore(1),
        mode="inprocess_db",
    )

    with (
        patch("provena.jobs.runner.claim_next_job", side_effect=fake_claim),
        patch(
            "provena.jobs.runner.get_next_delayed_job_delay_seconds",
            new=AsyncMock(return_value=None),
        ),
        patch("provena.jobs.runner.complete_job", new=AsyncMock(return_value=True)),
        patch("provena.jobs.runner.renew_lease", new=AsyncMock(return_value=True)),
        patch("provena.jobs.runner.is_job_cancel_requested", new=AsyncMock(return_value=False)),
    ):
        await runner.drain_once()

    assert max_active == 1


def test_worker_db_cli_parser() -> None:
    parser = build_cli_parser()
    args = parser.parse_args(["--mode", "worker_db", "--poll-interval", "1.5", "--once"])
    assert args.mode == "worker_db"
    assert args.poll_interval == 1.5
    assert args.once is True
