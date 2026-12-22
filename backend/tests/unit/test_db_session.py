from __future__ import annotations

import re
import ssl
from uuid import uuid4

import pytest
from sqlalchemy.pool import AsyncAdaptedQueuePool, NullPool

from provena.db.models import Base
from provena.db.session import (
    build_chunk_embedding_knn_sql,
    build_engine_kwargs,
    create_db_engine,
    run_with_iterative_scan,
    serialize_halfvec_literal,
    validate_embedding_dim,
)

pytestmark = pytest.mark.unit

EXPECTED_27_TABLES = frozenset(
    {
        "users",
        "user_sessions",
        "workspaces",
        "embedding_profiles",
        "documents",
        "document_relations",
        "document_pages",
        "document_assets",
        "document_chunks",
        "chunk_embeddings",
        "conversations",
        "messages",
        "message_citations",
        "trace_steps",
        "provider_credentials",
        "routing_configs",
        "fallback_priorities",
        "provider_cooldowns",
        "provider_usage_events",
        "eval_datasets",
        "eval_cases",
        "eval_runs",
        "eval_results",
        "background_jobs",
        "quota_usage_daily",
        "demo_response_cache",
        "demo_rate_limit_buckets",
    }
)


def test_pgbouncer_mode_configures_nullpool_zero_caches_and_uuid_names() -> None:
    sanitized, kwargs = build_engine_kwargs(
        "postgresql+asyncpg://u:p@ep-x-pooler.neon.tech/provena?sslmode=require&channel_binding=require",
        pool_mode="pgbouncer",
        ssl_mode="require",
    )

    assert "sslmode" not in sanitized.url.lower()
    assert "channel_binding" not in sanitized.url.lower()
    assert kwargs["poolclass"] is NullPool
    assert "pool_size" not in kwargs
    assert "max_overflow" not in kwargs
    assert "pool_pre_ping" not in kwargs
    assert "pool_recycle" not in kwargs
    assert "pool_timeout" not in kwargs

    connect_args = kwargs["connect_args"]
    assert connect_args["statement_cache_size"] == 0
    assert connect_args["prepared_statement_cache_size"] == 0
    assert isinstance(connect_args["ssl"], ssl.SSLContext)

    name_fn = connect_args["prepared_statement_name_func"]
    names = {name_fn() for _ in range(10)}
    assert len(names) == 10
    assert all(re.fullmatch(r"__asyncpg_[0-9a-f]{32}__", n) for n in names)


def test_direct_mode_configures_bounded_async_queue_pool_and_pre_ping() -> None:
    _, kwargs = build_engine_kwargs(
        "postgresql+asyncpg://u:p@127.0.0.1:55432/provena",
        pool_mode="direct",
        ssl_mode="disable",
        pool_size=7,
        max_overflow=3,
    )

    assert kwargs["poolclass"] is AsyncAdaptedQueuePool
    assert kwargs["pool_pre_ping"] is True
    assert kwargs["pool_size"] == 7
    assert kwargs["max_overflow"] == 3
    assert "statement_cache_size" not in kwargs["connect_args"]
    assert "prepared_statement_cache_size" not in kwargs["connect_args"]
    assert "prepared_statement_name_func" not in kwargs["connect_args"]
    assert "ssl" not in kwargs["connect_args"]


async def test_create_db_engine_pgbouncer_uses_nullpool() -> None:
    engine = create_db_engine(
        "postgresql+asyncpg://u:p@ep-x-pooler.neon.tech/provena?sslmode=require",
        pool_mode="pgbouncer",
        ssl_mode="require",
    )
    try:
        assert isinstance(engine.sync_engine.pool, NullPool)
    finally:
        await engine.dispose()


@pytest.mark.parametrize("bad_dim", [True, False, "768", 768.0, 0, -1, 512, 4001, 4096])
def test_validate_embedding_dim_rejects_invalid_and_unconfigured_dims(bad_dim: object) -> None:
    with pytest.raises(ValueError, match=r"embedding_dim"):
        validate_embedding_dim(bad_dim)  # type: ignore[arg-type]


@pytest.mark.parametrize("dim", [768, 1024, 1536])
def test_build_knn_sql_emits_literal_dim_and_bare_cosine_order_by(dim: int) -> None:
    stmt = build_chunk_embedding_knn_sql(embedding_dim=dim)
    sql = str(stmt)

    assert f"ce.embedding_dim = {dim}" in sql
    assert "ce.embedding_dim = :embedding_dim" not in sql
    assert (
        f"ORDER BY ce.embedding::halfvec({dim}) <=> CAST(:query_embedding AS halfvec({dim}))" in sql
    )
    assert "LIMIT :limit" in sql
    assert "JOIN document_chunks" not in sql


def test_build_knn_sql_adds_filtered_join_when_chunk_filters_requested() -> None:
    stmt = build_chunk_embedding_knn_sql(
        embedding_dim=768,
        document_ids=[uuid4()],
        tags=["2025"],
        document_year=2025,
    )
    sql = str(stmt)

    assert "JOIN document_chunks AS dc ON dc.id = ce.chunk_id" in sql
    assert "dc.document_id = ANY(:document_ids)" in sql
    assert "dc.tags && :tags" in sql
    assert "dc.document_year = :document_year" in sql
    assert "ce.embedding_dim = 768" in sql


def test_serialize_halfvec_literal_validates_values_and_length() -> None:
    assert serialize_halfvec_literal([0.5, -0.25], 2) == "[0.5,-0.25]"

    with pytest.raises(ValueError, match="length"):
        serialize_halfvec_literal([0.1], 2)
    with pytest.raises(ValueError, match="finite"):
        serialize_halfvec_literal([float("nan"), 0.0], 2)
    with pytest.raises(ValueError, match="finite"):
        serialize_halfvec_literal([float("inf"), 0.0], 2)
    with pytest.raises(ValueError, match="number"):
        serialize_halfvec_literal([True, 0.0], 2)  # type: ignore[list-item]


@pytest.mark.parametrize("bad_max", [True, False, 0, -10, 1_000_001])
async def test_run_with_iterative_scan_rejects_bad_max_scan_tuples(bad_max: object) -> None:
    with pytest.raises(ValueError, match=r"max_scan_tuples"):
        async with run_with_iterative_scan(None, max_scan_tuples=bad_max):  # type: ignore[arg-type]
            pass


def test_orm_metadata_contains_exact_27_tables_and_packing_constraints() -> None:
    actual = frozenset(Base.metadata.tables.keys())
    assert actual == EXPECTED_27_TABLES
    assert len(actual) == 27

    ce = Base.metadata.tables["chunk_embeddings"]
    assert "created_at" not in ce.columns
    assert list(ce.columns.keys()) == [
        "chunk_id",
        "embedding_profile_id",
        "workspace_id",
        "embedding_dim",
        "embedding",
    ]
    assert ce.columns["embedding"].type.get_col_spec() == "HALFVEC"

    ep = Base.metadata.tables["embedding_profiles"]
    unique_col_sets = {
        tuple(c.name for c in constraint.columns)
        for constraint in ep.constraints
        if constraint.__class__.__name__ == "UniqueConstraint"
    }
    assert ("id", "dimensions") in unique_col_sets

    ws = Base.metadata.tables["workspaces"]
    assert ws.columns["embedding_profile_id"].nullable is True
