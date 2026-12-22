from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import MetaData
from sqlalchemy.orm import DeclarativeBase

from provena.core.config import MAX_HALFVEC_HNSW_DIMS

if TYPE_CHECKING:
    from collections.abc import Sequence

NAMING_CONVENTION: dict[str, str] = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    """Shared SQLAlchemy 2.x declarative base with deterministic constraint naming."""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)


def sql_in_check(column_name: str, values: Sequence[str], *, nullable: bool = False) -> str:
    """Build a deterministic PostgreSQL CHECK expression restricting a TEXT column to values."""
    quoted = ", ".join(f"'{val}'" for val in values)
    expr = f"{column_name} IN ({quoted})"
    if nullable:
        return f"{column_name} IS NULL OR {expr}"
    return expr


def hnsw_index_name(dim: int) -> str:
    """Return canonical partial expression HNSW index name for a given embedding dimension."""
    if isinstance(dim, bool) or not isinstance(dim, int) or not (1 <= dim <= MAX_HALFVEC_HNSW_DIMS):
        msg = f"Embedding dim {dim!r} must be an integer in 1..{MAX_HALFVEC_HNSW_DIMS}."
        raise ValueError(msg)
    return f"ix_chunk_embeddings_hnsw_{dim}"


def build_partial_hnsw_index_ddl(dim: int) -> str:
    """Build CREATE INDEX DDL for a partial expression halfvec cosine HNSW index."""
    idx_name = hnsw_index_name(dim)
    return (
        f"CREATE INDEX {idx_name} "
        f"ON chunk_embeddings "
        f"USING hnsw ((embedding::halfvec({dim})) halfvec_cosine_ops) "
        f"WHERE embedding_dim = {dim}"
    )
