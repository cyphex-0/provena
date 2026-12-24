from __future__ import annotations

import argparse
import asyncio
import contextlib
import os
import signal
import socket
from typing import TYPE_CHECKING, Any, Literal
from uuid import UUID, uuid4

import structlog
from sqlalchemy.exc import SQLAlchemyError

from provena.core.config import Settings, load_settings
from provena.core.errors import AllProvidersRateLimitedError, ErrorCode, ProvenaError
from provena.core.logging import configure_logging, redact_text, register_env_secrets
from provena.core.security import ByokKeyring
from provena.db.session import create_db_engine_from_settings, create_session_factory
from provena.jobs.handlers import (
    JobExecutionContext,
    JobHandlerRegistry,
    build_default_handler_registry,
)
from provena.jobs.repository import (
    ClaimedJob,
    SweepResult,
    claim_next_job,
    complete_job,
    fail_or_requeue_job,
    get_next_delayed_job_delay_seconds,
    is_job_cancel_requested,
    mark_job_cancelled,
    renew_lease,
    sweep_expired_leases,
    update_job_progress,
)
from provena.providers.adapters.base import ProviderCallError
from provena.providers.catalog import CatalogService, load_catalog_service
from provena.providers.router import ModelRouter, create_model_router
from provena.storage.base import ObjectStorage, create_object_storage

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

logger = structlog.get_logger("provena.jobs.runner")

RunnerMode = Literal["inprocess_db", "worker_db"]

_DEFAULT_SWEEP_MAX_RETRIES = 5
_DEFAULT_SWEEP_BACKOFF_SECONDS = 0.5
_MAX_SWEEP_BACKOFF_SECONDS = 15.0
_MIN_RATE_LIMIT_RETRY_DELAY = 5.0
_DEFAULT_RATE_LIMIT_RETRY_DELAY = 30.0
_DEFAULT_WORKER_POLL_INTERVAL = 2.0


def _default_lease_owner() -> str:
    return f"{socket.gethostname()}:{os.getpid()}:{uuid4().hex[:8]}"


def _classify_failure(exc: BaseException) -> tuple[bool, float, str]:
    """Return ``(retryable, retry_delay_seconds, error_code)`` for a handler exception."""
    if isinstance(exc, AllProvidersRateLimitedError):
        delay = max(
            _MIN_RATE_LIMIT_RETRY_DELAY,
            float(exc.retry_after_seconds or _DEFAULT_RATE_LIMIT_RETRY_DELAY),
        )
        return True, delay, exc.code.value
    if isinstance(exc, ProviderCallError):
        if exc.retryable:
            delay = max(
                _MIN_RATE_LIMIT_RETRY_DELAY,
                float(exc.retry_after_seconds or _DEFAULT_RATE_LIMIT_RETRY_DELAY),
            )
            return True, delay, exc.reason_code.upper()
        return False, 0.0, exc.reason_code.upper()
    if isinstance(exc, ProvenaError):
        return False, 0.0, exc.code.value
    return False, 0.0, ErrorCode.INTERNAL_ERROR.value


class JobRunner:
    """Durable ``SKIP LOCKED`` background job runner (event-driven idle-zero-polling)."""

    def __init__(  # noqa: PLR0913
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        settings: Settings,
        handlers: JobHandlerRegistry,
        storage: ObjectStorage,
        catalog: CatalogService,
        keyring: ByokKeyring,
        model_router: ModelRouter,
        heavy_task_semaphore: asyncio.Semaphore,
        wakeup_event: asyncio.Event | None = None,
        mode: RunnerMode = "inprocess_db",
        lease_owner: str | None = None,
        worker_poll_interval_seconds: float = _DEFAULT_WORKER_POLL_INTERVAL,
        sweep_max_retries: int = _DEFAULT_SWEEP_MAX_RETRIES,
        sweep_initial_backoff_seconds: float = _DEFAULT_SWEEP_BACKOFF_SECONDS,
    ) -> None:
        self._session_factory = session_factory
        self._settings = settings
        self._handlers = handlers
        self._storage = storage
        self._catalog = catalog
        self._keyring = keyring
        self._model_router = model_router
        self._heavy_task_semaphore = heavy_task_semaphore
        self._wakeup_event = wakeup_event if wakeup_event is not None else asyncio.Event()
        self._mode = mode
        self._lease_owner = lease_owner or _default_lease_owner()
        self._worker_poll_interval = max(0.05, worker_poll_interval_seconds)
        self._sweep_max_retries = max(1, sweep_max_retries)
        self._sweep_initial_backoff = max(0.0, sweep_initial_backoff_seconds)
        self._stop_event = asyncio.Event()
        self._in_flight_cancels: dict[UUID, asyncio.Event] = {}

    @property
    def wakeup_event(self) -> asyncio.Event:
        return self._wakeup_event

    @property
    def lease_owner(self) -> str:
        return self._lease_owner

    def request_stop(self) -> None:
        """Signal the runner loop to exit cleanly and wake any idle wait immediately."""
        self._stop_event.set()
        self._wakeup_event.set()

    def signal_cancel(self, job_id: UUID | None) -> None:
        """Signal cooperative cancellation to an in-flight job owned by this runner."""
        if job_id is None:
            return
        cancel_ev = self._in_flight_cancels.get(job_id)
        if cancel_ev is not None:
            cancel_ev.set()

    async def run_startup_sweep(self) -> SweepResult:
        """Sweep expired leases with exponential backoff (Neon cold wake-up safe)."""
        delay = self._sweep_initial_backoff
        last_exc: BaseException | None = None
        for attempt in range(1, self._sweep_max_retries + 1):
            if self._stop_event.is_set():
                return SweepResult(0, 0, 0)
            try:
                result = await sweep_expired_leases(self._session_factory)
            except asyncio.CancelledError:
                raise
            except (SQLAlchemyError, OSError, TimeoutError) as exc:
                last_exc = exc
                logger.warning(
                    "startup_stale_lease_sweep_retry",
                    attempt=attempt,
                    max_retries=self._sweep_max_retries,
                    backoff_seconds=delay,
                    error_type=type(exc).__name__,
                )
                if attempt >= self._sweep_max_retries:
                    break
                if await self._sleep_until_stop(delay):
                    return SweepResult(0, 0, 0)
                delay = min(_MAX_SWEEP_BACKOFF_SECONDS, max(delay * 2.0, 0.05))
            else:
                if result.requeued_count > 0:
                    self._wakeup_event.set()
                logger.info(
                    "startup_stale_lease_sweep_done",
                    requeued_count=result.requeued_count,
                    failed_count=result.failed_count,
                )
                return result

        logger.warning(
            "startup_stale_lease_sweep_exhausted",
            max_retries=self._sweep_max_retries,
            error_type=type(last_exc).__name__ if last_exc is not None else "unknown",
        )
        return SweepResult(0, 0, 0)

    async def _sleep_until_stop(self, wait_seconds: float) -> bool:
        """Sleep up to ``wait_seconds`` seconds, returning True early if stop was requested."""
        if wait_seconds <= 0.0:
            return self._stop_event.is_set()
        try:
            await asyncio.wait_for(self._stop_event.wait(), timeout=wait_seconds)
        except TimeoutError:
            return False
        return True

    async def _wait_for_wakeup_or_stop(self, wait_seconds: float | None) -> None:
        if self._stop_event.is_set():
            return
        if wait_seconds is None:
            await self._wakeup_event.wait()
            return
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self._wakeup_event.wait(), timeout=wait_seconds)

    async def _heartbeat_loop(
        self,
        *,
        job_id: UUID,
        cancel_event: asyncio.Event,
        stop_hb: asyncio.Event,
    ) -> None:
        interval = float(self._settings.JOB_HEARTBEAT_SECONDS)
        lease_seconds = self._settings.JOB_LEASE_SECONDS
        while not stop_hb.is_set():
            try:
                await asyncio.wait_for(stop_hb.wait(), timeout=interval)
            except TimeoutError:
                pass
            else:
                return
            try:
                still_owned = await renew_lease(
                    self._session_factory,
                    job_id=job_id,
                    lease_owner=self._lease_owner,
                    lease_seconds=lease_seconds,
                )
                if not still_owned:
                    logger.warning("job_lease_lost_or_cancelled", job_id=str(job_id))
                    cancel_event.set()
                    return
                if await is_job_cancel_requested(self._session_factory, job_id=job_id):
                    cancel_event.set()
                    return
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 — transient DB hiccup retried on next tick
                logger.warning("job_heartbeat_failed", job_id=str(job_id))

    async def _execute_claimed_job(self, job: ClaimedJob) -> None:  # noqa: C901
        handler = self._handlers.get(job.job_type)
        if handler is None:
            await fail_or_requeue_job(
                self._session_factory,
                job_id=job.id,
                lease_owner=self._lease_owner,
                error_message=f"No handler registered for job_type '{job.job_type}'.",
                error_code=ErrorCode.INTERNAL_ERROR.value,
                retryable=False,
            )
            return

        cancel_event = asyncio.Event()
        self._in_flight_cancels[job.id] = cancel_event
        stop_hb = asyncio.Event()
        hb_task = asyncio.create_task(
            self._heartbeat_loop(job_id=job.id, cancel_event=cancel_event, stop_hb=stop_hb)
        )

        async def _check_cancelled() -> bool:
            if cancel_event.is_set():
                return True
            if await is_job_cancel_requested(self._session_factory, job_id=job.id):
                cancel_event.set()
                return True
            return False

        async def _report_progress(patch: dict[str, Any]) -> None:
            await update_job_progress(
                self._session_factory,
                job_id=job.id,
                lease_owner=self._lease_owner,
                progress_patch=patch,
            )

        ctx = JobExecutionContext(
            job=job,
            session_factory=self._session_factory,
            settings=self._settings,
            storage=self._storage,
            catalog=self._catalog,
            keyring=self._keyring,
            model_router=self._model_router,
            heavy_task_semaphore=self._heavy_task_semaphore,
            cancel_event=cancel_event,
            check_cancelled=_check_cancelled,
            report_progress=_report_progress,
        )

        try:
            if await _check_cancelled():
                await mark_job_cancelled(
                    self._session_factory, job_id=job.id, lease_owner=self._lease_owner
                )
                return
            await handler(ctx)
        except asyncio.CancelledError:
            if self._stop_event.is_set():
                # Shutdown abort: leave lease to expire/recover cleanly rather than cancelling job.
                raise
            await mark_job_cancelled(
                self._session_factory, job_id=job.id, lease_owner=self._lease_owner
            )
            return
        except Exception as exc:  # noqa: BLE001 — durable runner must convert errors to job state
            retryable, retry_delay, err_code = _classify_failure(exc)
            logger.warning(
                "job_execution_failed",
                job_id=str(job.id),
                job_type=job.job_type,
                retryable=retryable,
                error_code=err_code,
                error_type=type(exc).__name__,
                error_detail=redact_text(str(exc))[:300],
            )
            await fail_or_requeue_job(
                self._session_factory,
                job_id=job.id,
                lease_owner=self._lease_owner,
                error_message=str(exc) or err_code,
                error_code=err_code,
                retryable=retryable,
                retry_delay_seconds=retry_delay,
            )
            return
        else:
            if cancel_event.is_set() or await is_job_cancel_requested(
                self._session_factory, job_id=job.id
            ):
                await mark_job_cancelled(
                    self._session_factory, job_id=job.id, lease_owner=self._lease_owner
                )
            else:
                await complete_job(
                    self._session_factory,
                    job_id=job.id,
                    lease_owner=self._lease_owner,
                    final_progress={"stage": "complete"},
                )
        finally:
            stop_hb.set()
            hb_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await hb_task
            self._in_flight_cancels.pop(job.id, None)

    async def drain_once(self) -> float | None:
        """Sequentially drain all claimable queued jobs (max 1 concurrent heavy job).

        Returns delay seconds until the earliest future-scheduled retry job, or ``None``
        when no queued delayed jobs remain.
        """
        while not self._stop_event.is_set():
            claimed = await claim_next_job(
                self._session_factory,
                lease_owner=self._lease_owner,
                lease_seconds=self._settings.JOB_LEASE_SECONDS,
            )
            if claimed is None:
                break
            await self._execute_claimed_job(claimed)
        return await get_next_delayed_job_delay_seconds(self._session_factory)

    async def run_forever(self) -> None:
        """Run startup sweep followed by event-driven (inprocess_db) or polling (worker_db) loop."""
        await self.run_startup_sweep()
        if self._mode == "worker_db":
            await self._run_worker_loop()
            return
        await self._run_inprocess_loop()

    async def _run_inprocess_loop(self) -> None:
        """Event-driven idle-zero-polling loop with ``event.clear()`` strictly BEFORE draining."""
        while not self._stop_event.is_set():
            # Critical lost-wakeup guard: clear BEFORE draining so concurrent commits
            # occurring during or after drain re-set the event and trigger an immediate re-drain.
            self._wakeup_event.clear()
            try:
                next_delay = await self.drain_once()
            except asyncio.CancelledError:
                raise
            except (SQLAlchemyError, OSError, TimeoutError) as exc:
                logger.warning("job_drain_transient_error", error_type=type(exc).__name__)
                await self._sleep_until_stop(min(5.0, max(self._sweep_initial_backoff, 0.5)))
                continue

            if self._stop_event.is_set():
                break
            if self._wakeup_event.is_set():
                continue
            await self._wait_for_wakeup_or_stop(wait_seconds=next_delay)

    async def _run_worker_loop(self) -> None:
        """Dedicated worker_db loop sharing identical SKIP LOCKED claim logic."""
        while not self._stop_event.is_set():
            try:
                next_delay = await self.drain_once()
            except asyncio.CancelledError:
                raise
            except (SQLAlchemyError, OSError, TimeoutError) as exc:
                logger.warning("worker_drain_transient_error", error_type=type(exc).__name__)
                await self._sleep_until_stop(self._worker_poll_interval)
                continue
            sleep_s = (
                min(self._worker_poll_interval, next_delay)
                if next_delay is not None
                else self._worker_poll_interval
            )
            await self._sleep_until_stop(sleep_s)


def build_cli_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Provena durable background job runner.")
    parser.add_argument(
        "--mode",
        choices=("worker_db", "inprocess_db"),
        default="worker_db",
        help="Runner execution mode (default: worker_db).",
    )
    parser.add_argument(
        "--poll-interval",
        type=float,
        default=_DEFAULT_WORKER_POLL_INTERVAL,
        help="Seconds between empty drains in worker_db mode.",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Run startup sweep plus one drain pass and exit.",
    )
    return parser


async def _run_cli(args: argparse.Namespace) -> None:
    settings = load_settings()
    configure_logging()
    register_env_secrets(settings)

    engine = create_db_engine_from_settings(settings)
    session_factory = create_session_factory(engine)
    storage = create_object_storage(settings)
    keyring = ByokKeyring.from_settings(settings)
    catalog = load_catalog_service(settings)
    model_router = create_model_router(
        session_factory=session_factory,
        settings=settings,
        catalog=catalog,
        keyring=keyring,
    )
    runner = JobRunner(
        session_factory=session_factory,
        settings=settings,
        handlers=build_default_handler_registry(),
        storage=storage,
        catalog=catalog,
        keyring=keyring,
        model_router=model_router,
        heavy_task_semaphore=asyncio.Semaphore(1),
        mode=args.mode,
        worker_poll_interval_seconds=args.poll_interval,
    )

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(NotImplementedError):
            loop.add_signal_handler(sig, runner.request_stop)

    try:
        if args.once:
            await runner.run_startup_sweep()
            await runner.drain_once()
        else:
            await runner.run_forever()
    finally:
        await engine.dispose()


def main(argv: list[str] | None = None) -> int:
    parser = build_cli_parser()
    args = parser.parse_args(argv)
    asyncio.run(_run_cli(args))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
