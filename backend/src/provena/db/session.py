from __future__ import annotations

import math
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal
from uuid import UUID, uuid4

from pgvector import HalfVector
from sqlalchemy import Text, bindparam, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import AsyncAdaptedQueuePool, NullPool

from provena.core.config import DEFAULT_INDEXED_EMBEDDING_DIMS, MAX_HALFVEC_HNSW_DIMS, Settings
from provena.db.dsn import DBSSLMode, SanitizedDSN, sanitize_dsn

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Sequence

    from sqlalchemy.sql.elements import TextClause

DBPoolMode = Literal["direct", "pgbouncer"]

DEFAULT_HNSW_MAX_SCAN_TUPLES = 20_000
_MIN_HNSW_MAX_SCAN_TUPLES = 1
_MAX_HNSW_MAX_SCAN_TUPLES = 1_000_000
_MAX_KNN_LIMIT = 1000


@dataclass(frozen=True)
class ChunkEmbeddingMatch:
    """Typed result row returned by the shared chunk_embeddings KNN query helper."""

    chunk_id: UUID
    embedding_profile_id: UUID
    workspace_id: UUID
    embedding_dim: int
    distance: float


def _uuid_prepared_statement_name() -> str:
    return f"__asyncpg_{uuid4().hex}__"


def _validate_positive_int(value: int, *, name: str, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        msg = f"{name} must be an integer (not bool)."
        raise ValueError(msg)  # noqa: TRY004 — explicit public ValueError contract
    if value < minimum or value > maximum:
        msg = f"{name} must satisfy {minimum} <= {name} <= {maximum} (got {value})."
        raise ValueError(msg)
    return value


def build_engine_kwargs(  # noqa: PLR0913 — explicit pool-tuning kwargs API
    database_url: str,
    *,
    pool_mode: DBPoolMode = "direct",
    ssl_mode: DBSSLMode = "disable",
    pool_size: int = 5,
    max_overflow: int = 5,
    pool_timeout: float = 30.0,
    pool_recycle: int = 1800,
    echo: bool = False,
) -> tuple[SanitizedDSN, dict[str, Any]]:
    """Build sanitized DSN and SQLAlchemy create_async_engine kwargs for the target pool mode."""
    sanitized = sanitize_dsn(database_url, ssl_mode=ssl_mode)
    connect_args = dict(sanitized.connect_args)
    kwargs: dict[str, Any] = {"echo": echo}

    if pool_mode == "pgbouncer":
        connect_args["statement_cache_size"] = 0
        connect_args["prepared_statement_cache_size"] = 0
        connect_args["prepared_statement_name_func"] = _uuid_prepared_statement_name
        kwargs["poolclass"] = NullPool
    else:
        kwargs["poolclass"] = AsyncAdaptedQueuePool
        kwargs["pool_pre_ping"] = True
        kwargs["pool_size"] = pool_size
        kwargs["max_overflow"] = max_overflow
        kwargs["pool_timeout"] = pool_timeout
        kwargs["pool_recycle"] = pool_recycle

    kwargs["connect_args"] = connect_args
    return sanitized, kwargs


def create_db_engine(  # noqa: PLR0913 — explicit pool-tuning kwargs API
    database_url: str,
    *,
    pool_mode: DBPoolMode = "direct",
    ssl_mode: DBSSLMode = "disable",
    pool_size: int = 5,
    max_overflow: int = 5,
    pool_timeout: float = 30.0,
    pool_recycle: int = 1800,
    echo: bool = False,
) -> AsyncEngine:
    """Create a dual-mode async SQLAlchemy engine (NullPool pgbouncer vs AsyncAdaptedQueuePool)."""
    sanitized, kwargs = build_engine_kwargs(
        database_url,
        pool_mode=pool_mode,
        ssl_mode=ssl_mode,
        pool_size=pool_size,
        max_overflow=max_overflow,
        pool_timeout=pool_timeout,
        pool_recycle=pool_recycle,
        echo=echo,
    )
    return create_async_engine(sanitized.sa_url, **kwargs)


def create_db_engine_from_settings(settings: Settings, *, echo: bool = False) -> AsyncEngine:
    """Instantiate the runtime async engine from validated application Settings."""
    return create_db_engine(
        settings.DATABASE_URL.get_secret_value(),
        pool_mode=settings.DB_POOL_MODE,
        ssl_mode=settings.DB_SSL_MODE,
        echo=echo,
    )


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    """Create an async session maker safe for post-commit ORM attribute access."""
    return async_sessionmaker(
        bind=engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
    )


@asynccontextmanager
async def run_with_iterative_scan(
    session: AsyncSession,
    *,
    max_scan_tuples: int = DEFAULT_HNSW_MAX_SCAN_TUPLES,
) -> AsyncIterator[AsyncSession]:
    """Execute SET LOCAL pgvector HNSW iterative scan guards inside an explicit transaction.

    Opens a top-level BEGIN...COMMIT transaction when ``session`` is idle, or a SAVEPOINT when
    nested inside an existing transaction (note: in PostgreSQL, SET LOCAL inside a SAVEPOINT
    remains active until the enclosing top-level transaction commits or rolls back).
    """
    validated_max = _validate_positive_int(
        max_scan_tuples,
        name="max_scan_tuples",
        minimum=_MIN_HNSW_MAX_SCAN_TUPLES,
        maximum=_MAX_HNSW_MAX_SCAN_TUPLES,
    )
    tx_ctx = session.begin_nested() if session.in_transaction() else session.begin()
    async with tx_ctx:
        await session.execute(text("SET LOCAL hnsw.iterative_scan = 'relaxed_order'"))
        await session.execute(text(f"SET LOCAL hnsw.max_scan_tuples = {validated_max}"))
        yield session


def validate_embedding_dim(
    embedding_dim: int,
    *,
    supported_dims: Sequence[int] = DEFAULT_INDEXED_EMBEDDING_DIMS,
) -> int:
    """Validate that embedding_dim is a non-bool integer in supported indexed halfvec dims."""
    if isinstance(embedding_dim, bool) or not isinstance(embedding_dim, int):
        msg = "embedding_dim must be an integer (not bool)."
        raise ValueError(msg)  # noqa: TRY004 — explicit public ValueError contract
    if embedding_dim <= 0 or embedding_dim > MAX_HALFVEC_HNSW_DIMS:
        msg = f"embedding_dim {embedding_dim} must satisfy 1 <= dim <= {MAX_HALFVEC_HNSW_DIMS}."
        raise ValueError(msg)
    allowed = frozenset(supported_dims)
    if embedding_dim not in allowed:
        msg = (
            f"embedding_dim {embedding_dim} is not in SUPPORTED_INDEXED_EMBEDDING_DIMS "
            f"({sorted(allowed)})."
        )
        raise ValueError(msg)
    return embedding_dim


def serialize_halfvec_literal(embedding: Sequence[float], expected_dim: int) -> str:
    """Validate dimension & finiteness and serialize an embedding vector to halfvec text."""
    if len(embedding) != expected_dim:
        msg = f"Embedding length {len(embedding)} does not match expected_dim={expected_dim}."
        raise ValueError(msg)

    floats: list[float] = []
    for idx, value in enumerate(embedding):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            msg = f"Embedding element at index {idx} must be a real number."
            raise ValueError(msg)  # noqa: TRY004 — explicit public ValueError contract
        num = float(value)
        if not math.isfinite(num):
            msg = f"Embedding element at index {idx} must be finite (got {num!r})."
            raise ValueError(msg)
        floats.append(num)

    encoded = HalfVector._to_db(floats)  # noqa: SLF001 — pure stdlib pgvector wire encoder
    if encoded is None:
        msg = "Failed to serialize halfvec embedding literal."
        raise ValueError(msg)
    return encoded


def build_chunk_embedding_knn_sql(  # noqa: PLR0913 — explicit SQL builder contract
    *,
    embedding_dim: int,
    supported_dims: Sequence[int] = DEFAULT_INDEXED_EMBEDDING_DIMS,
    document_ids: Sequence[UUID] | None = None,
    tags: Sequence[str] | None = None,
    document_year: int | None = None,
    only_searchable_documents: bool = False,
) -> TextClause:
    """Build the single shared KNN query SQL over chunk_embeddings.

    Embeds ``embedding_dim`` as a strictly validated literal integer so PostgreSQL proves the
    partial expression HNSW index predicate ``WHERE embedding_dim = D`` at plan time.
    """
    dim = validate_embedding_dim(embedding_dim, supported_dims=supported_dims)
    needs_chunk_join = (
        document_ids is not None
        or tags is not None
        or document_year is not None
        or only_searchable_documents
    )

    join_parts: list[str] = []
    if needs_chunk_join:
        join_parts.append("JOIN document_chunks AS dc ON dc.id = ce.chunk_id\n")
    if only_searchable_documents:
        join_parts.append("JOIN documents AS d ON d.id = dc.document_id\n")
    join_clause = "".join(join_parts)
    where_clauses = [
        f"ce.embedding_dim = {dim}",
        "ce.workspace_id = :workspace_id",
        "ce.embedding_profile_id = :embedding_profile_id",
    ]
    binds: list[Any] = [
        bindparam("query_embedding", type_=Text()),
        bindparam("workspace_id", type_=PG_UUID(as_uuid=True)),
        bindparam("embedding_profile_id", type_=PG_UUID(as_uuid=True)),
    ]

    if needs_chunk_join:
        where_clauses.append("dc.workspace_id = :workspace_id")
    if only_searchable_documents:
        where_clauses.append("d.workspace_id = :workspace_id")
        where_clauses.append("d.status NOT IN ('failed', 'cancelled')")
    if document_ids is not None:
        where_clauses.append("dc.document_id = ANY(:document_ids)")
        binds.append(bindparam("document_ids", type_=ARRAY(PG_UUID(as_uuid=True))))
    if tags is not None:
        where_clauses.append("dc.tags && :tags")
        binds.append(bindparam("tags", type_=ARRAY(Text())))
    if document_year is not None:
        if isinstance(document_year, bool) or not isinstance(document_year, int):
            msg = "document_year must be an integer (not bool)."
            raise ValueError(msg)
        where_clauses.append("dc.document_year = :document_year")

    where_sql = "\n  AND ".join(where_clauses)
    raw_sql = (
        "SELECT\n"
        "    ce.chunk_id,\n"
        "    ce.embedding_profile_id,\n"
        "    ce.workspace_id,\n"
        "    ce.embedding_dim,\n"
        f"    (ce.embedding::halfvec({dim}) <=> CAST(:query_embedding AS halfvec({dim}))) "
        "AS distance\n"
        "FROM chunk_embeddings AS ce\n"
        f"{join_clause}"
        f"WHERE {where_sql}\n"
        f"ORDER BY ce.embedding::halfvec({dim}) <=> CAST(:query_embedding AS halfvec({dim}))\n"
        "LIMIT :limit"
    )
    return text(raw_sql).bindparams(*binds)


async def query_chunk_embeddings(  # noqa: PLR0913 — explicit keyword-only query contract
    session: AsyncSession,
    *,
    query_embedding: Sequence[float],
    embedding_dim: int,
    workspace_id: UUID,
    embedding_profile_id: UUID,
    limit: int,
    supported_dims: Sequence[int] = DEFAULT_INDEXED_EMBEDDING_DIMS,
    max_scan_tuples: int = DEFAULT_HNSW_MAX_SCAN_TUPLES,
    document_ids: Sequence[UUID] | None = None,
    tags: Sequence[str] | None = None,
    document_year: int | None = None,
    only_searchable_documents: bool = False,
) -> list[ChunkEmbeddingMatch]:
    """Run iterative-scan cosine KNN search via the single shared chunk_embeddings helper."""
    valid_dim = validate_embedding_dim(embedding_dim, supported_dims=supported_dims)
    valid_limit = _validate_positive_int(limit, name="limit", minimum=1, maximum=_MAX_KNN_LIMIT)
    vec_literal = serialize_halfvec_literal(query_embedding, valid_dim)

    stmt = build_chunk_embedding_knn_sql(
        embedding_dim=valid_dim,
        supported_dims=supported_dims,
        document_ids=document_ids,
        tags=tags,
        document_year=document_year,
        only_searchable_documents=only_searchable_documents,
    )
    params: dict[str, Any] = {
        "query_embedding": vec_literal,
        "workspace_id": workspace_id,
        "embedding_profile_id": embedding_profile_id,
        "limit": valid_limit,
    }
    if document_ids is not None:
        params["document_ids"] = list(document_ids)
    if tags is not None:
        params["tags"] = list(tags)
    if document_year is not None:
        params["document_year"] = document_year

    async with run_with_iterative_scan(session, max_scan_tuples=max_scan_tuples):
        result = await session.execute(stmt, params)
        rows = result.mappings().all()

    return [
        ChunkEmbeddingMatch(
            chunk_id=row["chunk_id"],
            embedding_profile_id=row["embedding_profile_id"],
            workspace_id=row["workspace_id"],
            embedding_dim=row["embedding_dim"],
            distance=float(row["distance"]),
        )
        for row in rows
    ]
