from __future__ import annotations

import json
import os
import ssl
from dataclasses import dataclass
from typing import Any, Literal

from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError

from provena.core.config import DEFAULT_INDEXED_EMBEDDING_DIMS, MAX_HALFVEC_HNSW_DIMS

DBSSLMode = Literal["disable", "require"]

STRIPPED_QUERY_PARAMS: frozenset[str] = frozenset({"sslmode", "channel_binding"})
_VALID_PG_DRIVERS: frozenset[str] = frozenset({"postgres", "postgresql", "postgresql+asyncpg"})


@dataclass(frozen=True, repr=False)
class SanitizedDSN:
    """asyncpg-safe PostgreSQL DSN paired with SQLAlchemy connect_args."""

    url: str
    sa_url: URL
    connect_args: dict[str, Any]
    stripped_params: tuple[str, ...]

    def __repr__(self) -> str:
        safe_url = self.sa_url.render_as_string(hide_password=True)
        has_ssl = "ssl" in self.connect_args
        return (
            f"SanitizedDSN(url={safe_url!r}, has_ssl={has_ssl}, "
            f"stripped_params={self.stripped_params!r})"
        )


def sanitize_dsn(raw_dsn: str, *, ssl_mode: DBSSLMode = "disable") -> SanitizedDSN:
    """Normalize a PostgreSQL DSN for asyncpg, stripping sslmode/channel_binding params.

    When ``ssl_mode='require'``, attaches an explicit ``ssl.create_default_context()`` via
    ``connect_args`` so SQLAlchemy+asyncpg negotiates TLS cleanly against Neon and managed PG.
    """
    cleaned = raw_dsn.strip()
    if not cleaned:
        msg = "Database DSN must not be empty."
        raise ValueError(msg)

    try:
        parsed = make_url(cleaned)
    except (ArgumentError, ValueError) as exc:
        # Never echo raw DSN text because it may embed database credentials.
        msg = "Database DSN is malformed."
        raise ValueError(msg) from exc

    if parsed.drivername.lower() not in _VALID_PG_DRIVERS:
        msg = (
            f"Unsupported database driver scheme {parsed.drivername!r}; "
            "expected postgres://, postgresql://, or postgresql+asyncpg://."
        )
        raise ValueError(msg)

    stripped: list[str] = []
    preserved_query: dict[str, str | tuple[str, ...]] = {}
    for key, value in parsed.query.items():
        if key.lower() in STRIPPED_QUERY_PARAMS:
            stripped.append(key.lower())
        else:
            preserved_query[key] = value

    sa_url = parsed.set(drivername="postgresql+asyncpg", query=preserved_query)
    connect_args: dict[str, Any] = {}
    if ssl_mode == "require":
        connect_args["ssl"] = ssl.create_default_context()

    return SanitizedDSN(
        url=sa_url.render_as_string(hide_password=False),
        sa_url=sa_url,
        connect_args=connect_args,
        stripped_params=tuple(sorted(set(stripped))),
    )


def get_database_url_direct_from_env() -> str:
    """Read DATABASE_URL_DIRECT strictly from env (never falling back to DATABASE_URL)."""
    raw = os.environ.get("DATABASE_URL_DIRECT", "").strip()
    if not raw:
        msg = (
            "DATABASE_URL_DIRECT is required for Alembic migrations and DDL "
            "(never falls back to pooled DATABASE_URL)."
        )
        raise ValueError(msg)
    return raw


def get_db_ssl_mode_from_env() -> DBSSLMode:
    """Read and validate DB_SSL_MODE from env (defaults to 'disable')."""
    raw = os.environ.get("DB_SSL_MODE", "disable").strip()
    if raw == "disable":
        return "disable"
    if raw == "require":
        return "require"
    msg = f"Invalid DB_SSL_MODE {raw!r}; expected 'disable' or 'require'."
    raise ValueError(msg)


def get_indexed_embedding_dims_from_env() -> tuple[int, ...]:
    """Read and validate SUPPORTED_INDEXED_EMBEDDING_DIMS for DDL/migration scripts."""
    raw = os.environ.get("SUPPORTED_INDEXED_EMBEDDING_DIMS", "").strip()
    if not raw:
        return DEFAULT_INDEXED_EMBEDDING_DIMS

    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        msg = "SUPPORTED_INDEXED_EMBEDDING_DIMS must be a valid JSON integer array."
        raise ValueError(msg) from exc

    if not isinstance(parsed, list) or not parsed:
        msg = "SUPPORTED_INDEXED_EMBEDDING_DIMS must be a non-empty JSON integer array."
        raise ValueError(msg)

    dims: list[int] = []
    seen: set[int] = set()
    for item in parsed:
        if isinstance(item, bool) or not isinstance(item, int):
            msg = "SUPPORTED_INDEXED_EMBEDDING_DIMS entries must be integers (not booleans)."
            raise ValueError(msg)  # noqa: TRY004 — explicit public ValueError contract
        if item <= 0 or item > MAX_HALFVEC_HNSW_DIMS:
            msg = (
                f"SUPPORTED_INDEXED_EMBEDDING_DIMS entry {item} must satisfy "
                f"1 <= dim <= {MAX_HALFVEC_HNSW_DIMS}."
            )
            raise ValueError(msg)
        if item in seen:
            msg = f"SUPPORTED_INDEXED_EMBEDDING_DIMS contains duplicate dimension {item}."
            raise ValueError(msg)
        seen.add(item)
        dims.append(item)
    return tuple(dims)
