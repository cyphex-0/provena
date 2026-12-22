from __future__ import annotations

import os
from typing import TYPE_CHECKING

import pytest
from sqlalchemy.pool import NullPool

from provena.db.dsn import get_db_ssl_mode_from_env
from provena.db.session import create_db_engine, create_session_factory

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession


def resolve_test_database_url() -> str:
    raw = os.environ.get("TEST_DATABASE_URL_DIRECT") or os.environ.get("DATABASE_URL_DIRECT")
    if not raw or not raw.strip():
        pytest.skip(
            "Set DATABASE_URL_DIRECT (or TEST_DATABASE_URL_DIRECT) to run DB integration tests."
        )
    return raw.strip()


@pytest.fixture
async def db_engine() -> AsyncIterator[AsyncEngine]:
    url = resolve_test_database_url()
    ssl_mode = get_db_ssl_mode_from_env()
    # Use direct pool mode with NullPool via create_db_engine pgbouncer-safe isolation per test
    # so pytest-asyncio per-test event loops never share pooled asyncpg connections.
    engine = create_db_engine(url, pool_mode="direct", ssl_mode=ssl_mode)
    # Dispose underlying pool cleanly and override to NullPool only inside tests that verify direct.
    await engine.dispose()
    null_engine = create_db_engine(url, pool_mode="pgbouncer", ssl_mode=ssl_mode)
    assert isinstance(null_engine.sync_engine.pool, NullPool)
    try:
        yield null_engine
    finally:
        await null_engine.dispose()


@pytest.fixture
async def db_session(db_engine: AsyncEngine) -> AsyncIterator[AsyncSession]:
    session_factory = create_session_factory(db_engine)
    async with session_factory() as session:
        yield session
