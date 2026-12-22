from __future__ import annotations

from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, Field

from provena.api.deps import (
    AuthServiceDep,
    CsrfCheckDep,
    DbSessionDep,
    OptionalPrincipalDep,
    PrincipalDep,
    SettingsDep,
    StorageDep,
)
from provena.auth.dependencies import (
    clear_session_cookie,
    extract_client_ip,
    extract_session_token,
    set_session_cookie,
)

router = APIRouter(prefix="/auth", tags=["auth"])


class SessionResponse(BaseModel):
    session_id: UUID
    is_anonymous: bool
    user_id: UUID | None = None
    email: str | None = None
    auth_transport: Literal["cookie", "bearer"]
    session_token: str | None = None


class RegisterRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=8, max_length=1024)


class RegisterResponse(BaseModel):
    user_id: UUID
    email: str
    is_anonymous: bool
    migrated_workspaces: int
    migrated_credentials: int
    session_token: str | None = None


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=1024)
    merge_anonymous_workspaces: bool = False


class LoginResponse(BaseModel):
    user_id: UUID
    email: str
    is_anonymous: bool
    merged_workspaces: int
    session_token: str | None = None


class LogoutResponse(BaseModel):
    ok: bool


class MeResponse(BaseModel):
    session_id: UUID
    user_id: UUID | None = None
    email: str | None = None
    is_anonymous: bool
    auth_transport: Literal["cookie", "bearer"]
    turnstile_mode: Literal["off", "optional"]
    upload_strategy: Literal["direct_backend", "presigned_s3"]
    privacy_notices: list[str]


@router.post("/session", response_model=SessionResponse)
async def bootstrap_session(
    request: Request,
    response: Response,
    settings: SettingsDep,
    db: DbSessionDep,
    auth_service: AuthServiceDep,
    _csrf: CsrfCheckDep,
) -> SessionResponse:
    existing_token = extract_session_token(request, settings)
    client_ip = extract_client_ip(request, settings.TRUSTED_PROXY_COUNT)
    result = await auth_service.bootstrap_or_validate_session(
        db,
        existing_token=existing_token,
        client_ip=client_ip,
    )
    if settings.AUTH_TRANSPORT == "cookie":
        set_session_cookie(response, result.raw_token, settings)
        returned_token: str | None = None
    else:
        returned_token = result.raw_token

    return SessionResponse(
        session_id=result.principal.session_id,
        is_anonymous=result.principal.is_anonymous,
        user_id=result.principal.user_id,
        email=result.principal.email,
        auth_transport=settings.AUTH_TRANSPORT,
        session_token=returned_token,
    )


@router.post("/register", response_model=RegisterResponse, status_code=201)
async def register_account(  # noqa: PLR0913, PLR0917 — FastAPI DI parameters
    payload: RegisterRequest,
    request: Request,
    response: Response,
    settings: SettingsDep,
    db: DbSessionDep,
    auth_service: AuthServiceDep,
    principal: PrincipalDep,
    _csrf: CsrfCheckDep,
) -> RegisterResponse:
    client_ip = extract_client_ip(request, settings.TRUSTED_PROXY_COUNT)
    result = await auth_service.register(
        db,
        current_principal=principal,
        email=payload.email,
        password=payload.password,
        client_ip=client_ip,
    )
    if settings.AUTH_TRANSPORT == "cookie":
        set_session_cookie(response, result.raw_token, settings)
        returned_token: str | None = None
    else:
        returned_token = result.raw_token

    assert result.principal.user_id is not None  # noqa: S101 — guaranteed by register()
    return RegisterResponse(
        user_id=result.principal.user_id,
        email=result.email,
        is_anonymous=False,
        migrated_workspaces=result.migrated_workspaces,
        migrated_credentials=result.migrated_credentials,
        session_token=returned_token,
    )


@router.post("/login", response_model=LoginResponse)
async def login_account(  # noqa: PLR0913, PLR0917 — FastAPI DI parameters
    payload: LoginRequest,
    request: Request,
    response: Response,
    settings: SettingsDep,
    db: DbSessionDep,
    auth_service: AuthServiceDep,
    optional_principal: OptionalPrincipalDep,
    _csrf: CsrfCheckDep,
) -> LoginResponse:
    client_ip = extract_client_ip(request, settings.TRUSTED_PROXY_COUNT)
    result = await auth_service.login(
        db,
        email=payload.email,
        password=payload.password,
        current_principal=optional_principal,
        merge_anonymous_workspaces=payload.merge_anonymous_workspaces,
        client_ip=client_ip,
    )
    if settings.AUTH_TRANSPORT == "cookie":
        set_session_cookie(response, result.raw_token, settings)
        returned_token: str | None = None
    else:
        returned_token = result.raw_token

    assert result.principal.user_id is not None  # noqa: S101 — guaranteed by login()
    return LoginResponse(
        user_id=result.principal.user_id,
        email=result.email,
        is_anonymous=False,
        merged_workspaces=result.merged_workspaces,
        session_token=returned_token,
    )


@router.post("/logout", response_model=LogoutResponse)
async def logout_account(  # noqa: PLR0913, PLR0917 — FastAPI DI parameters
    response: Response,
    settings: SettingsDep,
    db: DbSessionDep,
    storage: StorageDep,
    auth_service: AuthServiceDep,
    principal: PrincipalDep,
    _csrf: CsrfCheckDep,
) -> LogoutResponse:
    await auth_service.logout(db, principal=principal, storage=storage)
    if settings.AUTH_TRANSPORT == "cookie":
        clear_session_cookie(response, settings)
    return LogoutResponse(ok=True)


@router.get("/me", response_model=MeResponse)
async def get_me(
    request: Request,
    settings: SettingsDep,
    principal: PrincipalDep,
) -> MeResponse:
    privacy_notices = list(getattr(request.app.state, "privacy_notices", ()))
    return MeResponse(
        session_id=principal.session_id,
        user_id=principal.user_id,
        email=principal.email,
        is_anonymous=principal.is_anonymous,
        auth_transport=settings.AUTH_TRANSPORT,
        turnstile_mode=settings.TURNSTILE_MODE,
        upload_strategy=settings.UPLOAD_STRATEGY,
        privacy_notices=privacy_notices,
    )
