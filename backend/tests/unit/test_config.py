from __future__ import annotations

import ast
import base64
import json
import secrets
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from provena.core.config import Settings, load_settings

REPO_ROOT = Path(__file__).resolve().parents[3]
BACKEND_ROOT = REPO_ROOT / "backend"
SRC_ROOT = BACKEND_ROOT / "src" / "provena"
CATALOG_PATH = BACKEND_ROOT / "config" / "provider_catalog.json"


def _make_kek_b64(length: int = 32) -> str:
    return base64.b64encode(secrets.token_bytes(length)).decode("ascii")


def _base_env() -> dict[str, Any]:
    return {
        "APP_ENV": "development",
        "PUBLIC_FRONTEND_ORIGIN": "http://localhost:3000",
        "PUBLIC_BACKEND_ORIGIN": "http://localhost:8000",
        "DATABASE_URL": "postgresql+asyncpg://provena:localpass@localhost:5432/provena",
        "DATABASE_URL_DIRECT": "postgresql+asyncpg://provena:localpass@localhost:5432/provena",
        "DB_POOL_MODE": "direct",
        "DB_SSL_MODE": "disable",
        "SUPPORTED_INDEXED_EMBEDDING_DIMS": "[768,1024,1536]",
        "STORAGE_BACKEND": "local",
        "LOCAL_STORAGE_PATH": "/data/storage",
        "ASSET_URL_SIGNING_KEY": "a" * 32,
        "UPLOAD_STRATEGY": "direct_backend",
        "AUTH_TRANSPORT": "cookie",
        "COOKIE_SECURE": False,
        "BYOK_KEK_KEYS": json.dumps({"v1": _make_kek_b64(32)}),
        "BYOK_ACTIVE_KEK_VERSION": "v1",
        "BYOK_FINGERPRINT_KEY": "f" * 32,
        "JOB_RUNNER_MODE": "inprocess_db",
        "WEB_CONCURRENCY": 1,
        "MAX_CONCURRENT_INGEST_JOBS": 1,
        "JOB_LEASE_SECONDS": 120,
        "JOB_HEARTBEAT_SECONDS": 20,
        "ARGON2_MEMORY_COST_KIB": 65536,
        "ARGON2_TIME_COST": 3,
        "ARGON2_PARALLELISM": 4,
    }


def _parse_dotenv_template(path: Path) -> dict[str, str]:
    parsed: dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        if len(val) >= 2 and val[0] == val[-1] and val[0] in {"'", '"'}:
            val = val[1:-1]
        parsed[key.strip()] = val
    return parsed


@pytest.mark.unit
def test_valid_local_and_cloud_settings() -> None:
    local = Settings(**_base_env())
    assert local.STORAGE_BACKEND == "local"
    assert local.SUPPORTED_INDEXED_EMBEDDING_DIMS == [768, 1024, 1536]
    assert local.WEB_CONCURRENCY == 1
    assert local.ASSET_URL_SIGNING_KEY is not None

    cloud_env = _base_env()
    cloud_env.update(
        {
            "APP_ENV": "production",
            "PUBLIC_FRONTEND_ORIGIN": "https://provena.vercel.app",
            "PUBLIC_BACKEND_ORIGIN": "https://provena.onrender.com",
            "DB_POOL_MODE": "pgbouncer",
            "DB_SSL_MODE": "require",
            "STORAGE_BACKEND": "s3",
            "ASSET_URL_SIGNING_KEY": None,
            "S3_ENDPOINT_URL": "https://storage.example.neon.tech",
            "S3_ADDRESSING_STYLE": "path",
            "S3_BUCKET": "provena-bucket",
            "S3_REGION": "ap-southeast-1",
            "S3_ACCESS_KEY_ID": "access-key-example",
            "S3_SECRET_ACCESS_KEY": "secret-key-example",
            "UPLOAD_STRATEGY": "presigned_s3",
            "AUTH_TRANSPORT": "bearer",
            "COOKIE_SECURE": True,
            "ARGON2_MEMORY_COST_KIB": 19456,
            "ARGON2_TIME_COST": 2,
            "ARGON2_PARALLELISM": 1,
        }
    )
    cloud = Settings(**cloud_env)
    assert cloud.STORAGE_BACKEND == "s3"
    assert cloud.AUTH_TRANSPORT == "bearer"
    assert cloud.UPLOAD_STRATEGY == "presigned_s3"


@pytest.mark.unit
@pytest.mark.parametrize(
    ("auth_transport", "upload_strategy", "storage_backend"),
    [
        ("cookie", "direct_backend", "local"),
        ("bearer", "direct_backend", "local"),
        ("cookie", "presigned_s3", "s3"),
        ("bearer", "presigned_s3", "s3"),
    ],
)
def test_allowed_auth_upload_storage_combos(
    auth_transport: str, upload_strategy: str, storage_backend: str
) -> None:
    env = _base_env()
    env.update(
        {
            "AUTH_TRANSPORT": auth_transport,
            "UPLOAD_STRATEGY": upload_strategy,
            "STORAGE_BACKEND": storage_backend,
        }
    )
    if storage_backend == "s3":
        env.update(
            {
                "S3_ENDPOINT_URL": "https://storage.example.neon.tech",
                "S3_BUCKET": "bkt",
                "S3_REGION": "ap-southeast-1",
                "S3_ACCESS_KEY_ID": "ak",
                "S3_SECRET_ACCESS_KEY": "sk",
            }
        )
    s = Settings(**env)
    assert auth_transport == s.AUTH_TRANSPORT
    assert upload_strategy == s.UPLOAD_STRATEGY


@pytest.mark.unit
def test_rejects_presigned_s3_with_local_storage() -> None:
    env = _base_env()
    env["UPLOAD_STRATEGY"] = "presigned_s3"
    env["STORAGE_BACKEND"] = "local"
    with pytest.raises(ValidationError, match="presigned_s3"):
        Settings(**env)


@pytest.mark.unit
def test_rejects_invalid_auth_transport_and_upload_strategy() -> None:
    env = _base_env()
    env["AUTH_TRANSPORT"] = "jwt_query"
    with pytest.raises(ValidationError):
        Settings(**env)

    env2 = _base_env()
    env2["UPLOAD_STRATEGY"] = "vercel_proxy"
    with pytest.raises(ValidationError):
        Settings(**env2)


@pytest.mark.unit
def test_rejects_missing_s3_fields_when_storage_is_s3() -> None:
    env = _base_env()
    env.update({"STORAGE_BACKEND": "s3", "UPLOAD_STRATEGY": "presigned_s3"})
    with pytest.raises(ValidationError, match="S3_"):
        Settings(**env)


@pytest.mark.unit
@pytest.mark.parametrize("bad_key", [None, "", "   ", "too-short-key"])
def test_rejects_missing_or_short_asset_url_signing_key_in_local_mode(
    bad_key: str | None,
) -> None:
    env = _base_env()
    env["STORAGE_BACKEND"] = "local"
    env["ASSET_URL_SIGNING_KEY"] = bad_key
    with pytest.raises(ValidationError, match="ASSET_URL_SIGNING_KEY"):
        Settings(**env)


@pytest.mark.unit
@pytest.mark.parametrize(
    "bad_keks",
    [
        "",
        "{}",
        "not-json",
        '["not-an-object"]',
        '{"v1": "not!valid!base64!"}',
        json.dumps({"v1": _make_kek_b64(16)}),
        json.dumps({"v1": _make_kek_b64(31)}),
        json.dumps({"v1": _make_kek_b64(33)}),
        '{"": "' + _make_kek_b64(32) + '"}',
    ],
)
def test_rejects_invalid_byok_kek_keys_without_echoing_secret(bad_keks: str) -> None:
    env = _base_env()
    env["BYOK_KEK_KEYS"] = bad_keks
    with pytest.raises(ValidationError) as exc_info:
        Settings(**env)
    msg = str(exc_info.value)
    if len(bad_keks) >= 16 and bad_keks.startswith("{") and ":" in bad_keks:
        raw_val = next(iter(json.loads(bad_keks).values()))
        assert raw_val not in msg


@pytest.mark.unit
def test_rejects_missing_active_kek_version() -> None:
    env = _base_env()
    env["BYOK_ACTIVE_KEK_VERSION"] = "v2"
    with pytest.raises(ValidationError, match="BYOK_ACTIVE_KEK_VERSION"):
        Settings(**env)


@pytest.mark.unit
def test_rejects_short_byok_fingerprint_key_without_echoing_secret() -> None:
    short_secret = "super-short-secret-value-123"  # noqa: S105
    env = _base_env()
    env["BYOK_FINGERPRINT_KEY"] = short_secret
    with pytest.raises(ValidationError) as exc_info:
        Settings(**env)
    assert short_secret not in str(exc_info.value)


@pytest.mark.unit
def test_rejects_web_concurrency_gt_1_for_inprocess_db() -> None:
    env = _base_env()
    env["JOB_RUNNER_MODE"] = "inprocess_db"
    env["WEB_CONCURRENCY"] = 2
    with pytest.raises(ValidationError, match="WEB_CONCURRENCY"):
        Settings(**env)

    env_worker = _base_env()
    env_worker["JOB_RUNNER_MODE"] = "worker_db"
    env_worker["WEB_CONCURRENCY"] = 2
    assert Settings(**env_worker).WEB_CONCURRENCY == 2


@pytest.mark.unit
def test_rejects_invalid_job_runner_bounds() -> None:
    env = _base_env()
    env["MAX_CONCURRENT_INGEST_JOBS"] = 2
    with pytest.raises(ValidationError, match="MAX_CONCURRENT_INGEST_JOBS"):
        Settings(**env)

    env2 = _base_env()
    env2["JOB_HEARTBEAT_SECONDS"] = 120
    env2["JOB_LEASE_SECONDS"] = 120
    with pytest.raises(ValidationError, match="JOB_HEARTBEAT_SECONDS"):
        Settings(**env2)


@pytest.mark.unit
@pytest.mark.parametrize(
    ("memory", "time_cost", "parallelism"),
    [
        (0, 3, 4),
        (4096, 3, 4),
        (65536, 0, 4),
        (65536, 3, 0),
        (65536, 25, 4),
        (65536, 3, 32),
    ],
)
def test_rejects_invalid_argon2_params(memory: int, time_cost: int, parallelism: int) -> None:
    env = _base_env()
    env["ARGON2_MEMORY_COST_KIB"] = memory
    env["ARGON2_TIME_COST"] = time_cost
    env["ARGON2_PARALLELISM"] = parallelism
    with pytest.raises(ValidationError):
        Settings(**env)


@pytest.mark.unit
@pytest.mark.parametrize(
    "bad_dims",
    [
        "[]",
        "[0]",
        "[-768]",
        "[768, 4001]",
        "[768, 768]",
        "[true]",
        "not-json",
    ],
)
def test_rejects_invalid_supported_indexed_embedding_dims(bad_dims: str) -> None:
    env = _base_env()
    env["SUPPORTED_INDEXED_EMBEDDING_DIMS"] = bad_dims
    with pytest.raises(ValidationError):
        Settings(**env)


@pytest.mark.unit
def test_warns_on_db_ssl_disable_in_production() -> None:
    env = _base_env()
    env.update(
        {
            "APP_ENV": "production",
            "PUBLIC_FRONTEND_ORIGIN": "https://provena.vercel.app",
            "PUBLIC_BACKEND_ORIGIN": "https://provena.onrender.com",
            "AUTH_TRANSPORT": "bearer",
            "COOKIE_SECURE": True,
            "DB_SSL_MODE": "disable",
        }
    )
    with pytest.warns(UserWarning, match="DB_SSL_MODE=disable"):
        Settings(**env)


@pytest.mark.unit
def test_rejects_insecure_cookie_and_wildcard_cors_in_production() -> None:
    env = _base_env()
    env.update(
        {
            "APP_ENV": "production",
            "PUBLIC_FRONTEND_ORIGIN": "https://provena.vercel.app",
            "PUBLIC_BACKEND_ORIGIN": "https://provena.onrender.com",
            "DB_SSL_MODE": "require",
            "AUTH_TRANSPORT": "cookie",
            "COOKIE_SECURE": False,
        }
    )
    with pytest.raises(ValidationError, match="COOKIE_SECURE"):
        Settings(**env)

    env2 = _base_env()
    env2.update(
        {
            "APP_ENV": "production",
            "PUBLIC_FRONTEND_ORIGIN": "*",
            "PUBLIC_BACKEND_ORIGIN": "https://provena.onrender.com",
            "DB_SSL_MODE": "require",
            "AUTH_TRANSPORT": "bearer",
            "COOKIE_SECURE": True,
        }
    )
    with pytest.raises(ValidationError, match="PUBLIC_FRONTEND_ORIGIN"):
        Settings(**env2)


@pytest.mark.unit
def test_load_settings_reads_os_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key, value in _base_env().items():
        monkeypatch.setenv(key, str(value).lower() if isinstance(value, bool) else str(value))
    loaded = load_settings()
    assert loaded.BYOK_ACTIVE_KEK_VERSION == "v1"


@pytest.mark.unit
@pytest.mark.parametrize("template_name", [".env.docker.example", ".env.cloud.example"])
def test_env_templates_match_settings_fields_zero_drift(template_name: str) -> None:
    template_vars = _parse_dotenv_template(REPO_ROOT / template_name)
    backend_vars = {
        k: v
        for k, v in template_vars.items()
        if not k.startswith("NEXT_PUBLIC_") and not k.startswith("POSTGRES_")
    }
    assert set(backend_vars.keys()) == set(Settings.model_fields.keys())

    # Substitute synthetic valid 32-byte secrets so templates construct cleanly.
    backend_vars["BYOK_KEK_KEYS"] = json.dumps({"v1": _make_kek_b64(32)})
    backend_vars["BYOK_FINGERPRINT_KEY"] = "f" * 32
    if backend_vars.get("STORAGE_BACKEND") == "local":
        backend_vars["ASSET_URL_SIGNING_KEY"] = "s" * 32
    else:
        backend_vars["S3_ENDPOINT_URL"] = "https://storage.example.neon.tech"
        backend_vars["S3_BUCKET"] = "provena-bucket"
        backend_vars["S3_REGION"] = "ap-southeast-1"
        backend_vars["S3_ACCESS_KEY_ID"] = "ak-example"
        backend_vars["S3_SECRET_ACCESS_KEY"] = "sk-example"  # noqa: S105
    if backend_vars.get("APP_ENV") == "production":
        backend_vars["PUBLIC_FRONTEND_ORIGIN"] = "https://provena.vercel.app"
        backend_vars["PUBLIC_BACKEND_ORIGIN"] = "https://provena.onrender.com"
        backend_vars["DATABASE_URL"] = "postgresql+asyncpg://u:p@ep.neon.tech/db?sslmode=require"
        backend_vars["DATABASE_URL_DIRECT"] = (
            "postgresql+asyncpg://u:p@ep.neon.tech/db?sslmode=require"
        )
        backend_vars["TURNSTILE_SITE_KEY"] = "ts-site-key"
        backend_vars["TURNSTILE_SECRET_KEY"] = "ts-secret-key"  # noqa: S105

    settings = Settings(**backend_vars)
    assert settings.WEB_CONCURRENCY == 1


@pytest.mark.unit
def test_zero_hardcoded_catalog_model_ids_or_base_urls_in_src() -> None:
    catalog = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    forbidden_literals: set[str] = set()
    for model in catalog["models"]:
        forbidden_literals.add(model["model_id"])
    for provider in catalog["providers"]:
        base_url = provider.get("base_url")
        if base_url:
            forbidden_literals.add(base_url)
    assert forbidden_literals

    hits: list[str] = []
    for py_file in sorted(SRC_ROOT.rglob("*.py")):
        source = py_file.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                hits.extend(
                    f"{py_file.relative_to(BACKEND_ROOT)}:{node.lineno}: {literal}"
                    for literal in forbidden_literals
                    if literal in node.value
                )
    assert hits == []
