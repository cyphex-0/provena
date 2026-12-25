from __future__ import annotations

import base64
import json
import secrets
import warnings
from pathlib import Path
from typing import Any

import pytest
import yaml

from provena.core.config import Settings

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[3]
RENDER_YAML_PATH = REPO_ROOT / "render.yaml"

EXPECTED_SYNC_FALSE_KEYS: frozenset[str] = frozenset(
    {
        "PUBLIC_FRONTEND_ORIGIN",
        "PUBLIC_BACKEND_ORIGIN",
        "INTERNAL_WAKEUP_TOKEN",
        "DATABASE_URL",
        "DATABASE_URL_DIRECT",
        "ASSET_URL_SIGNING_KEY",
        "S3_ENDPOINT_URL",
        "S3_BUCKET",
        "S3_REGION",
        "S3_ACCESS_KEY_ID",
        "S3_SECRET_ACCESS_KEY",
        "BYOK_KEK_KEYS",
        "BYOK_FINGERPRINT_KEY",
        "REDIS_URL",
        "TURNSTILE_MODE",
        "TURNSTILE_SITE_KEY",
        "TURNSTILE_SECRET_KEY",
        "SYSTEM_GEMINI_API_KEY",
        "SYSTEM_OPENROUTER_API_KEY",
        "SYSTEM_GROQ_API_KEY",
        "SYSTEM_CF_ACCOUNT_ID",
        "SYSTEM_CF_API_TOKEN",
        "SYSTEM_JINA_API_KEY",
        "SYSTEM_COHERE_API_KEY",
    }
)


def _load_render_service() -> tuple[str, dict[str, Any]]:
    raw_text = RENDER_YAML_PATH.read_text(encoding="utf-8")
    parsed = yaml.safe_load(raw_text)
    assert isinstance(parsed, dict)
    services = parsed.get("services")
    assert isinstance(services, list)
    assert len(services) == 1
    svc = services[0]
    assert isinstance(svc, dict)
    return raw_text, svc


def _env_entries_by_key(svc: dict[str, Any]) -> dict[str, dict[str, Any]]:
    env_vars = svc.get("envVars")
    assert isinstance(env_vars, list)
    by_key: dict[str, dict[str, Any]] = {}
    for entry in env_vars:
        assert isinstance(entry, dict)
        key = entry.get("key")
        assert isinstance(key, str)
        assert key
        assert key not in by_key, f"Duplicate envVar key in render.yaml: {key}"
        by_key[key] = entry
    return by_key


def _make_kek_b64() -> str:
    return base64.b64encode(secrets.token_bytes(32)).decode("ascii")


def test_render_blueprint_service_spec_and_build_filter() -> None:
    raw_text, svc = _load_render_service()
    assert "CHANGE_ME_" not in raw_text

    assert svc["type"] == "web"
    assert svc["name"] == "provena-api"
    assert svc["runtime"] == "docker"
    assert svc["plan"] == "free"
    assert svc["region"] == "singapore"
    assert svc["branch"] == "main"
    assert svc["dockerfilePath"] == "./backend/Dockerfile"
    assert svc["dockerContext"] == "./backend"
    assert svc["healthCheckPath"] == "/api/v1/health"
    assert svc["autoDeployTrigger"] == "commit"
    assert "autoDeploy" not in svc

    build_filter = svc.get("buildFilter")
    assert isinstance(build_filter, dict)
    paths = set(build_filter.get("paths", []))
    assert {"backend/**", "contracts/**", "render.yaml"}.issubset(paths)


def test_render_blueprint_env_parity_and_secret_hygiene() -> None:
    _raw_text, svc = _load_render_service()
    by_key = _env_entries_by_key(svc)

    # Render injects PORT dynamically; never pin it in envVars.
    assert "PORT" not in by_key
    assert not any(k.startswith("POSTGRES_") for k in by_key)
    assert not any(k.startswith("NEXT_PUBLIC_") for k in by_key)

    assert set(by_key.keys()) == set(Settings.model_fields.keys())
    assert len(by_key) == 80

    sync_false_keys: set[str] = set()
    static_values: dict[str, str] = {}
    for key, entry in by_key.items():
        if "sync" in entry:
            assert entry["sync"] is False, f"{key} must use sync: false"
            assert "value" not in entry, f"{key} with sync: false must not set value:"
            sync_false_keys.add(key)
        else:
            assert "value" in entry, f"{key} must specify either value: or sync: false"
            assert isinstance(entry["value"], str), (
                f"{key} static value must be a quoted YAML string, got {type(entry['value'])}"
            )
            static_values[key] = entry["value"]

    assert sync_false_keys == EXPECTED_SYNC_FALSE_KEYS

    expected_invariants = {
        "APP_ENV": "production",
        "DB_POOL_MODE": "pgbouncer",
        "DB_SSL_MODE": "require",
        "STORAGE_BACKEND": "s3",
        "S3_ADDRESSING_STYLE": "path",
        "UPLOAD_STRATEGY": "presigned_s3",
        "AUTH_TRANSPORT": "bearer",
        "COOKIE_SECURE": "true",
        "TRUSTED_PROXY_COUNT": "1",
        "ARGON2_MEMORY_COST_KIB": "19456",
        "ARGON2_TIME_COST": "2",
        "ARGON2_PARALLELISM": "1",
        "JOB_RUNNER_MODE": "inprocess_db",
        "WEB_CONCURRENCY": "1",
        "MAX_CONCURRENT_INGEST_JOBS": "1",
        "PDF_ISOLATION_MODE": "subprocess",
        "ALLOW_PRIVATE_CUSTOM_ENDPOINTS": "false",
        "ALLOW_HTTP_CUSTOM_ENDPOINTS": "false",
    }
    for key, expected_val in expected_invariants.items():
        assert static_values[key] == expected_val, f"{key} must equal {expected_val!r}"


@pytest.mark.parametrize("turnstile_mode", ["off", "optional"])
def test_render_blueprint_boots_settings_cleanly(turnstile_mode: str) -> None:
    _raw_text, svc = _load_render_service()
    by_key = _env_entries_by_key(svc)

    env: dict[str, Any] = {key: entry["value"] for key, entry in by_key.items() if "value" in entry}
    env.update(
        {
            "PUBLIC_FRONTEND_ORIGIN": "https://provena.vercel.app",
            "PUBLIC_BACKEND_ORIGIN": "https://provena-api.onrender.com",
            "INTERNAL_WAKEUP_TOKEN": "",
            "DATABASE_URL": (
                "postgresql+asyncpg://user:pass@ep-demo-pooler.ap-southeast-1.aws.neon.tech/"
                "neondb?sslmode=require&channel_binding=require"
            ),
            "DATABASE_URL_DIRECT": (
                "postgresql+asyncpg://user:pass@ep-demo.ap-southeast-1.aws.neon.tech/"
                "neondb?sslmode=require&channel_binding=require"
            ),
            "ASSET_URL_SIGNING_KEY": "",
            "S3_ENDPOINT_URL": "https://storage.example.neon.tech",
            "S3_BUCKET": "provena-prod",
            "S3_REGION": "ap-southeast-1",
            "S3_ACCESS_KEY_ID": "ak-placeholder",
            "S3_SECRET_ACCESS_KEY": "sk-placeholder",
            "BYOK_KEK_KEYS": json.dumps({"v1": _make_kek_b64()}),
            "BYOK_FINGERPRINT_KEY": "f" * 32,
            "REDIS_URL": "",
            "TURNSTILE_MODE": turnstile_mode,
            "TURNSTILE_SITE_KEY": "ts-site-key" if turnstile_mode == "optional" else "",
            "TURNSTILE_SECRET_KEY": "ts-secret-key" if turnstile_mode == "optional" else "",
            "SYSTEM_GEMINI_API_KEY": "",
            "SYSTEM_OPENROUTER_API_KEY": "",
            "SYSTEM_GROQ_API_KEY": "",
            "SYSTEM_CF_ACCOUNT_ID": "",
            "SYSTEM_CF_API_TOKEN": "",
            "SYSTEM_JINA_API_KEY": "",
            "SYSTEM_COHERE_API_KEY": "",
        }
    )

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        settings = Settings(**env)

    assert caught == []
    assert settings.APP_ENV == "production"
    assert settings.DB_POOL_MODE == "pgbouncer"
    assert settings.DB_SSL_MODE == "require"
    assert settings.STORAGE_BACKEND == "s3"
    assert settings.UPLOAD_STRATEGY == "presigned_s3"
    assert settings.AUTH_TRANSPORT == "bearer"
    assert settings.WEB_CONCURRENCY == 1
    assert settings.MAX_CONCURRENT_INGEST_JOBS == 1
    assert turnstile_mode == settings.TURNSTILE_MODE
    assert settings.ASSET_URL_SIGNING_KEY is None
    assert settings.REDIS_URL is None
    assert settings.INTERNAL_WAKEUP_TOKEN is None
