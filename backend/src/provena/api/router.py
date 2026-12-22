from __future__ import annotations

from fastapi import APIRouter

from provena.api.v1 import auth, demo, health, providers, workspaces

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(demo.router)
api_router.include_router(workspaces.router)
api_router.include_router(providers.router)
