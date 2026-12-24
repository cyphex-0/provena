from __future__ import annotations

import hmac
from importlib.metadata import PackageNotFoundError, version
from io import BytesIO
from typing import Annotated, Literal
from uuid import uuid4

import structlog
from fastapi import APIRouter, Header, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy import text

from provena.api.deps import JobWakeupEventDep, SessionFactoryDep, SettingsDep
from provena.core.errors import ErrorCode, ForbiddenError, ProvenaError
from provena.db.base import hnsw_index_name
from provena.jobs.repository import notify_job_wakeup, sweep_expired_leases

router = APIRouter(tags=["health"])
logger = structlog.get_logger("provena.health")


def _app_version() -> str:
    try:
        return version("provena")
    except PackageNotFoundError:
        return "0.1.0"


class HealthResponse(BaseModel):
    status: Literal["ok"]
    version: str
    job_runner_mode: str


class ReadinessResponse(BaseModel):
    status: Literal["ready", "degraded"]
    db_ok: bool
    pgvector_extversion: str | None
    storage_ok: bool
    indexed_embedding_dims: list[int]
    missing_hnsw_indexes: list[str]


@router.get("/health", response_model=HealthResponse)
async def health_check(settings: SettingsDep) -> HealthResponse:
    """Strictly DB-free liveness probe (Render 5s HTTP check target; never /ready)."""
    return HealthResponse(
        status="ok",
        version=_app_version(),
        job_runner_mode=settings.JOB_RUNNER_MODE,
    )


async def _probe_database(
    request: Request,
    expected_dims: list[int],
) -> tuple[bool, str | None, list[str]]:
    expected_names = [hnsw_index_name(dim) for dim in expected_dims]
    factory = request.app.state.session_factory
    try:
        async with factory() as session:
            await session.execute(text("SELECT 1"))
            ext_ver = (
                await session.execute(
                    text("SELECT extversion FROM pg_extension WHERE extname = 'vector'")
                )
            ).scalar_one_or_none()
            found_rows = (
                (
                    await session.execute(
                        text(
                            "SELECT indexname FROM pg_indexes "
                            "WHERE schemaname = current_schema() "
                            "AND tablename = 'chunk_embeddings' "
                            "AND indexname = ANY(:names)"
                        ),
                        {"names": expected_names},
                    )
                )
                .scalars()
                .all()
            )
            found_set = set(found_rows)
            missing = [name for name in expected_names if name not in found_set]
            return True, str(ext_ver) if ext_ver is not None else None, missing
    except Exception:
        logger.exception("readiness_db_probe_failed")
        return False, None, expected_names


async def _probe_storage(request: Request) -> bool:
    storage = request.app.state.storage
    probe_key = f".healthcheck/{uuid4().hex}"
    payload = b"ok"
    try:
        await storage.put_stream(probe_key, BytesIO(payload), content_type="text/plain")
        roundtrip = await storage.get_bytes(probe_key)
        return bool(roundtrip == payload)
    except Exception:
        logger.exception("readiness_storage_probe_failed")
        return False
    finally:
        try:
            await storage.delete(probe_key)
        except Exception:  # noqa: BLE001 — readiness cleanup must not mask probe result
            logger.warning("readiness_storage_cleanup_failed", probe_key=probe_key)


@router.get("/ready", response_model=ReadinessResponse)
async def readiness_check(
    request: Request,
    settings: SettingsDep,
) -> ReadinessResponse | JSONResponse:
    """Deep readiness probe checking DB, pgvector, partial HNSW indexes, and ObjectStorage."""
    dims = list(settings.SUPPORTED_INDEXED_EMBEDDING_DIMS)
    db_ok, extversion, missing_hnsw = await _probe_database(request, dims)
    storage_ok = await _probe_storage(request)

    ready = db_ok and extversion is not None and storage_ok and not missing_hnsw
    body = ReadinessResponse(
        status="ready" if ready else "degraded",
        db_ok=db_ok,
        pgvector_extversion=extversion,
        storage_ok=storage_ok,
        indexed_embedding_dims=dims,
        missing_hnsw_indexes=missing_hnsw,
    )
    if not ready:
        return JSONResponse(status_code=503, content=body.model_dump(mode="json"))
    return body


class InternalWakeupResponse(BaseModel):
    swept_stale_leases: int
    woke_runner: bool


@router.post("/internal/wakeup", response_model=InternalWakeupResponse)
async def internal_wakeup(
    settings: SettingsDep,
    session_factory: SessionFactoryDep,
    wakeup_event: JobWakeupEventDep,
    x_internal_wakeup_token: Annotated[str | None, Header(alias="X-Internal-Wakeup-Token")] = None,
) -> InternalWakeupResponse:
    """Fail-closed stale-lease sweeper + in-process event wakeup for sleeping hosts."""
    if settings.INTERNAL_WAKEUP_TOKEN is None:
        msg = "Internal wakeup endpoint is disabled."
        raise ProvenaError(msg, code=ErrorCode.INTERNAL_ERROR, status_code=503)

    expected = settings.INTERNAL_WAKEUP_TOKEN.get_secret_value()
    if not expected.strip():
        msg = "Internal wakeup endpoint is disabled."
        raise ProvenaError(msg, code=ErrorCode.INTERNAL_ERROR, status_code=503)

    provided = x_internal_wakeup_token or ""
    if not provided or not hmac.compare_digest(provided.encode("utf-8"), expected.encode("utf-8")):
        msg = "Invalid or missing internal wakeup token."
        raise ForbiddenError(msg)

    result = await sweep_expired_leases(session_factory)
    notify_job_wakeup(wakeup_event)
    return InternalWakeupResponse(
        swept_stale_leases=result.total_swept,
        woke_runner=True,
    )
