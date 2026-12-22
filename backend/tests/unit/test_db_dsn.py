from __future__ import annotations

import ssl

import pytest

from provena.db.dsn import (
    STRIPPED_QUERY_PARAMS,
    SanitizedDSN,
    get_database_url_direct_from_env,
    get_db_ssl_mode_from_env,
    get_indexed_embedding_dims_from_env,
    sanitize_dsn,
)

pytestmark = pytest.mark.unit


def test_strips_sslmode_and_channel_binding_case_insensitively() -> None:
    raw = (
        "postgresql+asyncpg://provena:s3cr3t@ep-demo-pooler.ap-southeast-1.aws.neon.tech/"
        "provena?sslmode=require&CHANNEL_BINDING=require&application_name=provena&options=foo"
    )
    result = sanitize_dsn(raw, ssl_mode="require")

    assert isinstance(result, SanitizedDSN)
    assert "sslmode" not in result.url.lower()
    assert "channel_binding" not in result.url.lower()
    assert "application_name=provena" in result.url
    assert "options=foo" in result.url
    assert set(result.stripped_params) == set(STRIPPED_QUERY_PARAMS)
    assert isinstance(result.connect_args["ssl"], ssl.SSLContext)
    assert "s3cr3t" not in repr(result)


def test_disable_ssl_mode_omits_ssl_context() -> None:
    raw = "postgresql+asyncpg://provena:pw@127.0.0.1:55432/provena?sslmode=disable"
    result = sanitize_dsn(raw, ssl_mode="disable")

    assert "ssl" not in result.connect_args
    assert "sslmode" not in result.url.lower()
    assert result.stripped_params == ("sslmode",)


@pytest.mark.parametrize("scheme", ["postgres://", "postgresql://", "postgresql+asyncpg://"])
def test_normalizes_postgres_schemes_to_asyncpg(scheme: str) -> None:
    result = sanitize_dsn(f"{scheme}provena:pw@db.example.com:5432/provena", ssl_mode="disable")
    assert result.url.startswith("postgresql+asyncpg://")
    assert result.sa_url.drivername == "postgresql+asyncpg"


def test_special_characters_in_password_round_trip() -> None:
    raw = "postgresql://user:p%40ss%3Aw%2Frd%231@host.example.com:5432/provena?sslmode=require"
    result = sanitize_dsn(raw, ssl_mode="require")

    assert result.sa_url.password == "p@ss:w/rd#1"  # noqa: S105
    assert "sslmode" not in result.sa_url.query


@pytest.mark.parametrize(
    "bad_dsn",
    [
        "",
        "   ",
        "sqlite+aiosqlite:///tmp/test.db",
        "mysql+aiomysql://user:secret@localhost/db",
        "https://user:secret@example.com/db",
        "not-a-dsn",
    ],
)
def test_rejects_invalid_or_non_postgres_dsns_without_leaking_secret(bad_dsn: str) -> None:
    with pytest.raises(ValueError, match=r"empty|malformed|Unsupported") as exc_info:
        sanitize_dsn(bad_dsn, ssl_mode="disable")
    assert "secret" not in str(exc_info.value)


def test_get_database_url_direct_from_env_never_falls_back(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://u:p@pooled/provena")
    monkeypatch.delenv("DATABASE_URL_DIRECT", raising=False)
    with pytest.raises(ValueError, match="DATABASE_URL_DIRECT"):
        get_database_url_direct_from_env()

    monkeypatch.setenv("DATABASE_URL_DIRECT", "   ")
    with pytest.raises(ValueError, match="DATABASE_URL_DIRECT"):
        get_database_url_direct_from_env()

    monkeypatch.setenv("DATABASE_URL_DIRECT", "postgresql+asyncpg://u:p@direct/provena")
    assert get_database_url_direct_from_env() == "postgresql+asyncpg://u:p@direct/provena"


def test_get_db_ssl_mode_from_env_validates(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DB_SSL_MODE", raising=False)
    assert get_db_ssl_mode_from_env() == "disable"

    monkeypatch.setenv("DB_SSL_MODE", "require")
    assert get_db_ssl_mode_from_env() == "require"

    monkeypatch.setenv("DB_SSL_MODE", "verify-full")
    with pytest.raises(ValueError, match="DB_SSL_MODE"):
        get_db_ssl_mode_from_env()


def test_get_indexed_embedding_dims_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SUPPORTED_INDEXED_EMBEDDING_DIMS", raising=False)
    assert get_indexed_embedding_dims_from_env() == (768, 1024, 1536)

    monkeypatch.setenv("SUPPORTED_INDEXED_EMBEDDING_DIMS", "[768, 1024]")
    assert get_indexed_embedding_dims_from_env() == (768, 1024)

    monkeypatch.setenv("SUPPORTED_INDEXED_EMBEDDING_DIMS", "[768, true]")
    with pytest.raises(ValueError, match="SUPPORTED_INDEXED_EMBEDDING_DIMS"):
        get_indexed_embedding_dims_from_env()

    monkeypatch.setenv("SUPPORTED_INDEXED_EMBEDDING_DIMS", "[4096]")
    with pytest.raises(ValueError, match="4000"):
        get_indexed_embedding_dims_from_env()
