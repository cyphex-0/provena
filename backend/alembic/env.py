from __future__ import annotations

import asyncio
from logging.config import fileConfig
from typing import TYPE_CHECKING

from alembic import context
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from provena.db.dsn import (
    get_database_url_direct_from_env,
    get_db_ssl_mode_from_env,
    sanitize_dsn,
)
from provena.db.models import Base

if TYPE_CHECKING:
    from sqlalchemy.engine import Connection

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def _load_sanitized_direct_dsn() -> tuple[str, dict[str, object]]:
    raw_url = get_database_url_direct_from_env()
    ssl_mode = get_db_ssl_mode_from_env()
    sanitized = sanitize_dsn(raw_url, ssl_mode=ssl_mode)
    return sanitized.url, sanitized.connect_args


def run_migrations_offline() -> None:
    """Emit SQL offline using DATABASE_URL_DIRECT sanitized for asyncpg."""
    url, _ = _load_sanitized_direct_dsn()
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
        compare_server_default=True,
    )

    with context.begin_transaction():
        context.run_migrations()


def _do_run_migrations(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        compare_type=True,
        compare_server_default=True,
    )

    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    """Run online migrations strictly over DATABASE_URL_DIRECT with NullPool."""
    raw_url = get_database_url_direct_from_env()
    ssl_mode = get_db_ssl_mode_from_env()
    sanitized = sanitize_dsn(raw_url, ssl_mode=ssl_mode)

    connectable = create_async_engine(
        sanitized.sa_url,
        poolclass=NullPool,
        connect_args=sanitized.connect_args,
    )
    try:
        async with connectable.connect() as connection:
            await connection.run_sync(_do_run_migrations)
    finally:
        await connectable.dispose()


def run_migrations_online() -> None:
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
