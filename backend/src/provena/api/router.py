from __future__ import annotations

from fastapi import APIRouter

from provena.api.v1 import (
    auth,
    chat,
    demo,
    documents,
    evals,
    health,
    inspector,
    providers,
    workspaces,
)

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(demo.router)
api_router.include_router(workspaces.router)
api_router.include_router(documents.router)
api_router.include_router(inspector.router)
api_router.include_router(chat.router)
api_router.include_router(evals.router)
api_router.include_router(providers.router)
