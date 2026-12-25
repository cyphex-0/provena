from __future__ import annotations

import asyncio
import contextlib
import os
import re
import uuid
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Any

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware

from provena.api.router import api_router
from provena.auth.service import AuthService
from provena.auth.turnstile import TurnstileVerifier
from provena.chat.cancellation import ChatCancellationRegistry
from provena.core.config import Settings, load_settings
from provena.core.errors import register_exception_handlers
from provena.core.logging import (
    bind_log_context,
    configure_logging,
    register_env_secrets,
    unbind_log_context,
)
from provena.core.security import ByokKeyring, build_password_hasher
from provena.db.session import create_db_engine_from_settings, create_session_factory
from provena.demo.guard import DemoConcurrencyLimiter, DemoGuard
from provena.demo.rate_limit import SlidingWindowRateLimiter, create_demo_rate_limiter
from provena.jobs.handlers import build_default_handler_registry
from provena.jobs.runner import JobRunner
from provena.providers.catalog import CatalogService, load_catalog_service
from provena.providers.credentials import make_rebind_credential_owner_hook
from provena.providers.router import ModelRouter, create_model_router
from provena.storage.base import ObjectStorage, create_object_storage

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable

    from sqlalchemy.ext.asyncio import AsyncEngine

_SAFE_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_CORS_ALLOW_METHODS: tuple[str, ...] = ("GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS")
_CORS_ALLOW_HEADERS: tuple[str, ...] = (
    "Authorization",
    "Content-Type",
    "Range",
    "X-Request-ID",
    "X-Internal-Wakeup-Token",
)
_CORS_EXPOSE_HEADERS: tuple[str, ...] = (
    "X-Request-ID",
    "Retry-After",
    "Content-Disposition",
    "Accept-Ranges",
    "Content-Length",
    "Content-Range",
)


def _normalize_origin(raw: str) -> str:
    cleaned = raw.strip()
    if cleaned == "*":
        return "*"
    return cleaned.rstrip("/")


def _sanitize_request_id(header_value: str | None) -> str:
    if header_value:
        candidate = header_value.strip()
        if _SAFE_REQUEST_ID_RE.match(candidate):
            return candidate
    return str(uuid.uuid4())


def _build_job_runtime(  # noqa: PLR0913
    *,
    session_factory: Any,
    settings: Settings,
    storage: ObjectStorage,
    catalog: CatalogService,
    keyring: ByokKeyring,
    heavy_task_semaphore: asyncio.Semaphore,
    model_router: ModelRouter | None,
    job_runner: JobRunner | None,
    job_wakeup_event: asyncio.Event | None,
) -> tuple[ModelRouter, asyncio.Event, JobRunner]:
    resolved_model_router = (
        model_router
        if model_router is not None
        else create_model_router(
            session_factory=session_factory,
            settings=settings,
            catalog=catalog,
            keyring=keyring,
        )
    )
    resolved_wakeup_event = (
        job_wakeup_event
        if job_wakeup_event is not None
        else (job_runner.wakeup_event if job_runner is not None else asyncio.Event())
    )
    resolved_job_runner = (
        job_runner
        if job_runner is not None
        else JobRunner(
            session_factory=session_factory,
            settings=settings,
            handlers=build_default_handler_registry(),
            storage=storage,
            catalog=catalog,
            keyring=keyring,
            model_router=resolved_model_router,
            heavy_task_semaphore=heavy_task_semaphore,
            wakeup_event=resolved_wakeup_event,
            mode=settings.JOB_RUNNER_MODE,
        )
    )
    return resolved_model_router, resolved_wakeup_event, resolved_job_runner


def _build_lifespan(  # noqa: PLR0913, PLR0915 — explicit DI overrides for tests
    settings: Settings | None,
    *,
    engine: AsyncEngine | None,
    storage: ObjectStorage | None,
    auth_service: AuthService | None,
    catalog_service: CatalogService | None,
    byok_keyring: ByokKeyring | None,
    demo_guard: DemoGuard | None,
    demo_rate_limiter: SlidingWindowRateLimiter | None,
    turnstile_verifier: TurnstileVerifier | None,
    model_router: ModelRouter | None,
    job_runner: JobRunner | None,
    job_wakeup_event: asyncio.Event | None,
    start_job_runner: bool,
) -> Callable[[FastAPI], Any]:
    @asynccontextmanager
    async def lifespan(app_instance: FastAPI) -> AsyncIterator[None]:  # noqa: PLR0915
        resolved_settings = settings if settings is not None else load_settings()
        configure_logging()
        register_env_secrets(resolved_settings)

        owns_engine = engine is None
        resolved_engine = (
            engine if engine is not None else create_db_engine_from_settings(resolved_settings)
        )
        session_factory = create_session_factory(resolved_engine)
        resolved_storage = (
            storage if storage is not None else create_object_storage(resolved_settings)
        )
        resolved_keyring = (
            byok_keyring
            if byok_keyring is not None
            else ByokKeyring.from_settings(resolved_settings)
        )
        resolved_catalog = (
            catalog_service
            if catalog_service is not None
            else load_catalog_service(resolved_settings)
        )
        heavy_task_semaphore = asyncio.Semaphore(1)
        argon2_semaphore = asyncio.Semaphore(1)
        password_hasher = build_password_hasher(resolved_settings)
        resolved_auth_service = (
            auth_service
            if auth_service is not None
            else AuthService(
                session_ttl_hours=resolved_settings.SESSION_TTL_HOURS,
                ip_hash_key=resolved_settings.BYOK_FINGERPRINT_KEY.get_secret_value(),
                password_hasher=password_hasher,
                argon2_semaphore=argon2_semaphore,
                rebind_hook=make_rebind_credential_owner_hook(resolved_keyring),
            )
        )

        owns_rate_limiter = demo_rate_limiter is None and demo_guard is None
        resolved_rate_limiter = (
            demo_rate_limiter
            if demo_rate_limiter is not None
            else (
                demo_guard.rate_limiter
                if demo_guard is not None
                else create_demo_rate_limiter(resolved_settings, session_factory)
            )
        )
        resolved_turnstile = (
            turnstile_verifier
            if turnstile_verifier is not None
            else (
                demo_guard.turnstile
                if demo_guard is not None
                else TurnstileVerifier.from_settings(resolved_settings)
            )
        )
        resolved_concurrency = (
            demo_guard.concurrency
            if demo_guard is not None
            else DemoConcurrencyLimiter(
                max_per_session=resolved_settings.DEMO_MAX_CONCURRENT_PER_SESSION,
                max_global=resolved_settings.DEMO_MAX_CONCURRENT_GLOBAL,
            )
        )
        resolved_demo_guard = (
            demo_guard
            if demo_guard is not None
            else DemoGuard(
                settings=resolved_settings,
                session_factory=session_factory,
                rate_limiter=resolved_rate_limiter,
                turnstile=resolved_turnstile,
                concurrency=resolved_concurrency,
            )
        )
        resolved_model_router, resolved_wakeup_event, resolved_job_runner = _build_job_runtime(
            session_factory=session_factory,
            settings=resolved_settings,
            storage=resolved_storage,
            catalog=resolved_catalog,
            keyring=resolved_keyring,
            heavy_task_semaphore=heavy_task_semaphore,
            model_router=model_router,
            job_runner=job_runner,
            job_wakeup_event=job_wakeup_event,
        )

        app_instance.state.settings = resolved_settings
        app_instance.state.engine = resolved_engine
        app_instance.state.session_factory = session_factory
        app_instance.state.storage = resolved_storage
        app_instance.state.byok_keyring = resolved_keyring
        app_instance.state.catalog_service = resolved_catalog
        app_instance.state.password_hasher = password_hasher
        app_instance.state.auth_service = resolved_auth_service
        app_instance.state.demo_rate_limiter = resolved_rate_limiter
        app_instance.state.turnstile_verifier = resolved_turnstile
        app_instance.state.demo_concurrency_limiter = resolved_concurrency
        app_instance.state.demo_guard = resolved_demo_guard
        app_instance.state.model_router = resolved_model_router
        app_instance.state.chat_cancellation_registry = ChatCancellationRegistry()
        app_instance.state.job_wakeup_event = resolved_wakeup_event
        app_instance.state.job_runner = resolved_job_runner
        app_instance.state.heavy_task_semaphore = heavy_task_semaphore
        app_instance.state.argon2_semaphore = argon2_semaphore
        app_instance.state.privacy_notices = resolved_catalog.privacy_notices()
        app_instance.state.sse_poll_interval_seconds = 0.5
        app_instance.state.sse_heartbeat_interval_seconds = 15.0
        app_instance.state.chat_disconnect_poll_seconds = 0.05
        app_instance.state.chat_heartbeat_interval_seconds = 15.0

        runner_task: asyncio.Task[None] | None = None
        if start_job_runner and resolved_settings.JOB_RUNNER_MODE == "inprocess_db":
            runner_task = asyncio.create_task(resolved_job_runner.run_forever())

        try:
            yield
        finally:
            if runner_task is not None:
                resolved_job_runner.request_stop()
                runner_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await runner_task
            if owns_rate_limiter:
                await resolved_rate_limiter.close()
            if owns_engine:
                await resolved_engine.dispose()

    return lifespan


def create_app(  # noqa: PLR0913 — explicit DI overrides for tests
    settings: Settings | None = None,
    *,
    engine: AsyncEngine | None = None,
    storage: ObjectStorage | None = None,
    auth_service: AuthService | None = None,
    catalog_service: CatalogService | None = None,
    byok_keyring: ByokKeyring | None = None,
    demo_guard: DemoGuard | None = None,
    demo_rate_limiter: SlidingWindowRateLimiter | None = None,
    turnstile_verifier: TurnstileVerifier | None = None,
    model_router: ModelRouter | None = None,
    job_runner: JobRunner | None = None,
    job_wakeup_event: asyncio.Event | None = None,
    start_job_runner: bool = True,
) -> FastAPI:
    """Create and configure the Provena FastAPI application instance."""
    fastapi_app = FastAPI(
        title="Provena API",
        version="0.1.0",
        redirect_slashes=False,
        lifespan=_build_lifespan(
            settings,
            engine=engine,
            storage=storage,
            auth_service=auth_service,
            catalog_service=catalog_service,
            byok_keyring=byok_keyring,
            demo_guard=demo_guard,
            demo_rate_limiter=demo_rate_limiter,
            turnstile_verifier=turnstile_verifier,
            model_router=model_router,
            job_runner=job_runner,
            job_wakeup_event=job_wakeup_event,
            start_job_runner=start_job_runner,
        ),
    )

    if settings is not None:
        fastapi_app.state.settings = settings
        raw_origin = settings.PUBLIC_FRONTEND_ORIGIN
        auth_transport = settings.AUTH_TRANSPORT
    else:
        raw_origin = os.environ.get("PUBLIC_FRONTEND_ORIGIN", "http://localhost:3000")
        auth_transport = (
            "bearer" if os.environ.get("AUTH_TRANSPORT", "cookie") == "bearer" else "cookie"
        )

    frontend_origin = _normalize_origin(raw_origin)
    allow_credentials = frontend_origin != "*" and auth_transport == "cookie"

    @fastapi_app.middleware("http")
    async def request_id_middleware(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        req_id = _sanitize_request_id(request.headers.get("X-Request-ID"))
        request.state.request_id = req_id
        bind_log_context(request_id=req_id)
        try:
            response = await call_next(request)
        finally:
            unbind_log_context("request_id")
        response.headers["X-Request-ID"] = req_id
        return response

    # Registered AFTER request_id_middleware so CORS executes outermost (incl. preflight & errors).
    cors_kwargs: dict[str, Any] = {
        "allow_origins": [frontend_origin],
        "allow_credentials": allow_credentials,
        "allow_methods": list(_CORS_ALLOW_METHODS),
        "allow_headers": list(_CORS_ALLOW_HEADERS),
        "expose_headers": list(_CORS_EXPOSE_HEADERS),
    }
    fastapi_app.add_middleware(CORSMiddleware, **cors_kwargs)

    register_exception_handlers(fastapi_app)
    fastapi_app.include_router(api_router)
    return fastapi_app


app = create_app()
