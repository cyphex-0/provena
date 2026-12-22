from __future__ import annotations

import asyncio
import os
import re
import uuid
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Any

import structlog
from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware

from provena.api.router import api_router
from provena.auth.service import AuthService
from provena.core.config import Settings, load_provider_catalog, load_settings
from provena.core.errors import register_exception_handlers
from provena.core.logging import (
    bind_log_context,
    configure_logging,
    register_env_secrets,
    unbind_log_context,
)
from provena.core.security import build_password_hasher
from provena.db.session import create_db_engine_from_settings, create_session_factory
from provena.storage.base import ObjectStorage, create_object_storage

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable

    from sqlalchemy.ext.asyncio import AsyncEngine

_SAFE_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_CORS_ALLOW_METHODS: tuple[str, ...] = ("GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS")
_CORS_ALLOW_HEADERS: tuple[str, ...] = (
    "Authorization",
    "Content-Type",
    "X-Request-ID",
    "X-Internal-Wakeup-Token",
)
_CORS_EXPOSE_HEADERS: tuple[str, ...] = (
    "X-Request-ID",
    "Retry-After",
    "Content-Disposition",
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


def _load_privacy_notices(settings: Settings) -> tuple[str, ...]:
    logger = structlog.get_logger("provena.main")
    try:
        catalog = load_provider_catalog(
            settings.PROVIDER_CATALOG_PATH,
            pricing_path=settings.PRICING_CATALOG_PATH,
            supported_indexed_embedding_dims=settings.SUPPORTED_INDEXED_EMBEDDING_DIMS,
        )
    except (OSError, ValueError):
        logger.warning("provider_catalog_privacy_notices_unavailable")
        return ()

    seen: dict[str, None] = {}
    for provider in catalog.providers:
        if provider.privacy_tier == "free_tier_logs_prompts" and provider.privacy_notice:
            seen.setdefault(provider.privacy_notice, None)
    return tuple(seen.keys())


def _build_lifespan(
    settings: Settings | None,
    *,
    engine: AsyncEngine | None,
    storage: ObjectStorage | None,
    auth_service: AuthService | None,
) -> Callable[[FastAPI], Any]:
    @asynccontextmanager
    async def lifespan(app_instance: FastAPI) -> AsyncIterator[None]:
        resolved_settings = settings if settings is not None else load_settings()
        configure_logging()
        register_env_secrets(resolved_settings)

        owns_engine = engine is None
        resolved_engine = (
            engine if engine is not None else create_db_engine_from_settings(resolved_settings)
        )
        resolved_storage = (
            storage if storage is not None else create_object_storage(resolved_settings)
        )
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
            )
        )

        app_instance.state.settings = resolved_settings
        app_instance.state.engine = resolved_engine
        app_instance.state.session_factory = create_session_factory(resolved_engine)
        app_instance.state.storage = resolved_storage
        app_instance.state.password_hasher = password_hasher
        app_instance.state.auth_service = resolved_auth_service
        app_instance.state.heavy_task_semaphore = asyncio.Semaphore(1)
        app_instance.state.argon2_semaphore = argon2_semaphore
        app_instance.state.privacy_notices = _load_privacy_notices(resolved_settings)

        try:
            yield
        finally:
            if owns_engine:
                await resolved_engine.dispose()

    return lifespan


def create_app(
    settings: Settings | None = None,
    *,
    engine: AsyncEngine | None = None,
    storage: ObjectStorage | None = None,
    auth_service: AuthService | None = None,
) -> FastAPI:
    """Create and configure the Provena FastAPI application instance."""
    fastapi_app = FastAPI(
        title="Provena API",
        version="0.1.0",
        redirect_slashes=False,
        lifespan=_build_lifespan(
            settings, engine=engine, storage=storage, auth_service=auth_service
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
