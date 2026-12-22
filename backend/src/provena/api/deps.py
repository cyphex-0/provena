from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from provena.auth.dependencies import extract_session_token, verify_csrf_origin
from provena.auth.service import AuthService, Principal
from provena.core.config import Settings
from provena.core.errors import UnauthorizedError
from provena.core.security import ByokKeyring
from provena.demo.guard import DemoGuard
from provena.providers.catalog import CatalogService
from provena.storage.base import ObjectStorage


def get_settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def get_storage(request: Request) -> ObjectStorage:
    storage: ObjectStorage = request.app.state.storage
    return storage


def get_auth_service(request: Request) -> AuthService:
    auth_service: AuthService = request.app.state.auth_service
    return auth_service


def get_byok_keyring(request: Request) -> ByokKeyring:
    keyring: ByokKeyring = request.app.state.byok_keyring
    return keyring


def get_catalog_service(request: Request) -> CatalogService:
    catalog_service: CatalogService = request.app.state.catalog_service
    return catalog_service


def get_demo_guard(request: Request) -> DemoGuard:
    demo_guard: DemoGuard = request.app.state.demo_guard
    return demo_guard


def get_argon2_semaphore(request: Request) -> asyncio.Semaphore:
    sem: asyncio.Semaphore = request.app.state.argon2_semaphore
    return sem


def get_heavy_task_semaphore(request: Request) -> asyncio.Semaphore:
    sem: asyncio.Semaphore = request.app.state.heavy_task_semaphore
    return sem


async def get_db_session(request: Request) -> AsyncIterator[AsyncSession]:
    factory = request.app.state.session_factory
    async with factory() as session:
        yield session


def require_csrf(
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
) -> None:
    verify_csrf_origin(request, settings)


SettingsDep = Annotated[Settings, Depends(get_settings)]
DbSessionDep = Annotated[AsyncSession, Depends(get_db_session)]
StorageDep = Annotated[ObjectStorage, Depends(get_storage)]
AuthServiceDep = Annotated[AuthService, Depends(get_auth_service)]
ByokKeyringDep = Annotated[ByokKeyring, Depends(get_byok_keyring)]
CatalogServiceDep = Annotated[CatalogService, Depends(get_catalog_service)]
DemoGuardDep = Annotated[DemoGuard, Depends(get_demo_guard)]
Argon2SemaphoreDep = Annotated[asyncio.Semaphore, Depends(get_argon2_semaphore)]
HeavyTaskSemaphoreDep = Annotated[asyncio.Semaphore, Depends(get_heavy_task_semaphore)]
CsrfCheckDep = Annotated[None, Depends(require_csrf)]


async def get_optional_principal(
    request: Request,
    settings: SettingsDep,
    db: DbSessionDep,
    auth_service: AuthServiceDep,
) -> Principal | None:
    token = extract_session_token(request, settings)
    if not token:
        return None
    principal = await auth_service.get_principal_by_token(db, raw_token=token)
    if db.in_transaction():
        # End the auth lookup read transaction immediately so routes can open clean write TXs
        # and avoid holding DB transactions open across Argon2id or ObjectStorage calls.
        await db.rollback()
    return principal


async def get_current_principal(
    principal: Annotated[Principal | None, Depends(get_optional_principal)],
) -> Principal:
    if principal is None:
        raise UnauthorizedError
    return principal


OptionalPrincipalDep = Annotated[Principal | None, Depends(get_optional_principal)]
PrincipalDep = Annotated[Principal, Depends(get_current_principal)]
