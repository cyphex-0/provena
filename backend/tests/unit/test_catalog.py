from __future__ import annotations

import copy
import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import httpx
import pytest

from provena.core.config import (
    DEFAULT_INDEXED_EMBEDDING_DIMS,
    load_pricing_catalog,
    load_provider_catalog,
    validate_catalog_offline,
)

BACKEND_ROOT = Path(__file__).resolve().parents[2]
PROVIDER_CATALOG_PATH = BACKEND_ROOT / "config" / "provider_catalog.json"
PRICING_CATALOG_PATH = BACKEND_ROOT / "config" / "pricing_catalog.json"
VERIFY_SCRIPT_PATH = BACKEND_ROOT / "scripts" / "verify_catalog.py"


def _load_verify_module() -> Any:
    spec = importlib.util.spec_from_file_location("verify_catalog", VERIFY_SCRIPT_PATH)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _load_raw_catalogs() -> tuple[dict[str, Any], dict[str, Any]]:
    provider_raw = json.loads(PROVIDER_CATALOG_PATH.read_text(encoding="utf-8"))
    pricing_raw = json.loads(PRICING_CATALOG_PATH.read_text(encoding="utf-8"))
    return provider_raw, pricing_raw


@pytest.mark.unit
def test_repository_catalogs_pass_offline_gate() -> None:
    provider_raw, pricing_raw = _load_raw_catalogs()
    errors = validate_catalog_offline(provider_raw, pricing_raw, DEFAULT_INDEXED_EMBEDDING_DIMS)
    assert errors == []

    catalog = load_provider_catalog(
        PROVIDER_CATALOG_PATH,
        pricing_path=PRICING_CATALOG_PATH,
        supported_indexed_embedding_dims=DEFAULT_INDEXED_EMBEDDING_DIMS,
    )
    pricing = load_pricing_catalog(PRICING_CATALOG_PATH)

    assert len(catalog.providers) == 9
    assert len(catalog.models) == 20
    assert len(catalog.embedding_profiles) == 5
    assert len(pricing.model_rates) == 20

    profiles_by_model = {p.model_id: p for p in catalog.embedding_profiles}
    assert profiles_by_model["nvidia/nemotron-3.5-embed-8b:free"].native_dims == 4096
    assert profiles_by_model["nvidia/nemotron-3.5-embed-8b:free"].indexed_dims == 1536
    assert profiles_by_model["nvidia/nemotron-3.5-embed-8b:free"].mrl_truncate_to == 1536
    assert profiles_by_model["nvidia/nemotron-3.5-embed-8b:free"].normalization_mode == "l2_manual"
    assert profiles_by_model["nvidia/nemotron-3.5-embed-1b:free"].native_dims == 2048
    assert profiles_by_model["nvidia/nemotron-3.5-embed-1b:free"].indexed_dims == 1024
    assert profiles_by_model["nvidia/nemotron-3.5-embed-1b:free"].mrl_truncate_to == 1024
    assert profiles_by_model["nvidia/nemotron-3.5-embed-1b:free"].normalization_mode == "l2_manual"

    # Gemini entries are auth-gated candidate_unverified with null verified_at.
    gemini_models = [m for m in catalog.models if m.provider_id == "gemini"]
    assert len(gemini_models) == 5
    assert all(m.verification_status == "candidate_unverified" for m in gemini_models)
    assert all(m.verified_at is None for m in gemini_models)


@pytest.mark.unit
@pytest.mark.parametrize(
    ("provider_id", "banned_slug"),
    [
        ("gemini", "gemini-2.5-flash"),
        ("gemini", "gemini-2.5-pro"),
        ("openrouter", "google/gemini-2.5-flash:free"),
        ("groq", "llama-3.3-70b-versatile"),
        ("groq", "llama-3.1-8b-instant"),
        ("groq", "meta-llama/llama-4-scout-17b-16e-instruct"),
    ],
)
def test_offline_gate_catches_banned_slugs(provider_id: str, banned_slug: str) -> None:
    provider_raw, pricing_raw = _load_raw_catalogs()
    mutated = copy.deepcopy(provider_raw)
    mutated_pricing = copy.deepcopy(pricing_raw)

    sample_model = copy.deepcopy(mutated["models"][0])
    sample_model["provider_id"] = provider_id
    sample_model["model_id"] = banned_slug
    mutated["models"].append(sample_model)
    mutated_pricing["model_rates"][f"{provider_id}/{banned_slug}"] = {
        "input_per_1m_usd": 0.0,
        "output_per_1m_usd": 0.0,
        "tier": "free",
        "verification_status": "candidate_unverified",
        "verified_at": None,
    }

    errors = validate_catalog_offline(mutated, mutated_pricing, DEFAULT_INDEXED_EMBEDDING_DIMS)
    assert any("banned" in err.lower() for err in errors)


@pytest.mark.unit
def test_offline_gate_catches_missing_verification_status_and_verified_at() -> None:
    provider_raw, pricing_raw = _load_raw_catalogs()

    missing_status = copy.deepcopy(provider_raw)
    del missing_status["models"][0]["verification_status"]
    errs_status = validate_catalog_offline(
        missing_status, pricing_raw, DEFAULT_INDEXED_EMBEDDING_DIMS
    )
    assert any("verification_status" in err for err in errs_status)

    missing_verified_at = copy.deepcopy(provider_raw)
    del missing_verified_at["models"][0]["verified_at"]
    errs_date = validate_catalog_offline(
        missing_verified_at, pricing_raw, DEFAULT_INDEXED_EMBEDDING_DIMS
    )
    assert any("verified_at" in err for err in errs_date)

    null_on_public = copy.deepcopy(provider_raw)
    public_model = next(
        m for m in null_on_public["models"] if m["verification_status"] == "public_listed"
    )
    public_model["verified_at"] = None
    errs_public = validate_catalog_offline(
        null_on_public, pricing_raw, DEFAULT_INDEXED_EMBEDDING_DIMS
    )
    assert any("verified_at" in err for err in errs_public)


@pytest.mark.unit
def test_offline_gate_catches_untruncated_and_unmapped_embedding_dims() -> None:
    provider_raw, pricing_raw = _load_raw_catalogs()

    over_cap = copy.deepcopy(provider_raw)
    nemotron_8b = next(p for p in over_cap["embedding_profiles"] if "embed-8b" in p["model_id"])
    nemotron_8b["indexed_dims"] = 4096
    nemotron_8b["mrl_truncate_to"] = None
    errs_over = validate_catalog_offline(over_cap, pricing_raw, DEFAULT_INDEXED_EMBEDDING_DIMS)
    assert any("4000" in err for err in errs_over)

    missing_mrl = copy.deepcopy(provider_raw)
    nemotron_8b_2 = next(
        p for p in missing_mrl["embedding_profiles"] if "embed-8b" in p["model_id"]
    )
    nemotron_8b_2["mrl_truncate_to"] = None
    errs_mrl = validate_catalog_offline(missing_mrl, pricing_raw, DEFAULT_INDEXED_EMBEDDING_DIMS)
    assert any("mrl_truncate_to" in err for err in errs_mrl)

    unmapped = copy.deepcopy(provider_raw)
    nemotron_1b = next(p for p in unmapped["embedding_profiles"] if "embed-1b" in p["model_id"])
    nemotron_1b["indexed_dims"] = 2048
    nemotron_1b["mrl_truncate_to"] = None
    errs_unmapped = validate_catalog_offline(unmapped, pricing_raw, DEFAULT_INDEXED_EMBEDDING_DIMS)
    assert any("SUPPORTED_INDEXED_EMBEDDING_DIMS" in err for err in errs_unmapped)


@pytest.mark.unit
def test_offline_gate_catches_duplicate_space_and_dangling_refs() -> None:
    provider_raw, pricing_raw = _load_raw_catalogs()

    dup_space = copy.deepcopy(provider_raw)
    dup_space["embedding_profiles"][1]["space_key"] = dup_space["embedding_profiles"][0][
        "space_key"
    ]
    assert any(
        "space_key" in err
        for err in validate_catalog_offline(dup_space, pricing_raw, DEFAULT_INDEXED_EMBEDDING_DIMS)
    )

    dangling = copy.deepcopy(provider_raw)
    dangling["default_routing"]["fast_router"] = {
        "provider_id": "gemini",
        "model_id": "does-not-exist",
    }
    assert any(
        "does-not-exist" in err
        for err in validate_catalog_offline(dangling, pricing_raw, DEFAULT_INDEXED_EMBEDDING_DIMS)
    )

    missing_rate = copy.deepcopy(pricing_raw)
    first_key = next(iter(missing_rate["model_rates"].keys()))
    del missing_rate["model_rates"][first_key]
    assert any(
        first_key in err
        for err in validate_catalog_offline(
            provider_raw, missing_rate, DEFAULT_INDEXED_EMBEDDING_DIMS
        )
    )


@pytest.mark.unit
async def test_verify_catalog_warns_keyless_non_strict_and_fails_strict() -> None:
    mod = _load_verify_module()

    report_ok = await mod.run_verification(
        env={},
        catalog_path=PROVIDER_CATALOG_PATH,
        pricing_path=PRICING_CATALOG_PATH,
        strict=False,
    )
    assert report_ok.offline_errors == []
    assert report_ok.exit_code == 0
    assert any(r.status == "warn" for r in report_ok.provider_results)

    report_strict = await mod.run_verification(
        env={},
        catalog_path=PROVIDER_CATALOG_PATH,
        pricing_path=PRICING_CATALOG_PATH,
        strict=True,
    )
    assert report_strict.exit_code == 1


@pytest.mark.unit
async def test_verify_catalog_configured_key_failure_exits_1_and_redacts_secret() -> None:
    mod = _load_verify_module()
    fake_secret = "AIzaSyFakeSecretValueForTesting123456"  # noqa: S105
    seen_headers: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen_headers.update(dict(request.headers))
        return httpx.Response(401, json={"error": f"bad key {fake_secret}"})

    transport = httpx.MockTransport(handler)
    report = await mod.run_verification(
        env={"SYSTEM_GEMINI_API_KEY": fake_secret},
        catalog_path=PROVIDER_CATALOG_PATH,
        pricing_path=PRICING_CATALOG_PATH,
        strict=False,
        transport=transport,
    )
    assert report.exit_code == 1
    assert seen_headers.get("x-goog-api-key") == fake_secret
    gemini_result = next(r for r in report.provider_results if r.provider_id == "gemini")
    assert gemini_result.status == "fail"
    assert fake_secret not in gemini_result.message


@pytest.mark.unit
async def test_verify_catalog_configured_key_success_matches_models() -> None:
    mod = _load_verify_module()

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("authorization") == "Bearer gsk_fake_test_key_1234567890"
        return httpx.Response(
            200,
            json={
                "data": [
                    {"id": "openai/gpt-oss-120b"},
                    {"id": "openai/gpt-oss-20b"},
                    {"id": "qwen/qwen3.8-27b"},
                ]
            },
        )

    report = await mod.run_verification(
        env={"SYSTEM_GROQ_API_KEY": "gsk_fake_test_key_1234567890"},
        catalog_path=PROVIDER_CATALOG_PATH,
        pricing_path=PRICING_CATALOG_PATH,
        strict=False,
        transport=httpx.MockTransport(handler),
    )
    assert report.exit_code == 0
    groq_result = next(r for r in report.provider_results if r.provider_id == "groq")
    assert groq_result.status == "ok"
    assert groq_result.missing_models == []


@pytest.mark.unit
async def test_verify_catalog_follows_gemini_pagination() -> None:
    mod = _load_verify_module()
    seen_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_urls.append(str(request.url))
        page_token = request.url.params.get("pageToken")
        if page_token is None:
            return httpx.Response(
                200,
                json={
                    "models": [
                        {"name": "models/gemini-3.5-flash-lite"},
                        {"name": "models/gemini-3.1-flash-lite"},
                        {"name": "models/gemini-3.8-flash"},
                    ],
                    "nextPageToken": "page-2-token",
                },
            )
        assert page_token == "page-2-token"  # noqa: S105 — pagination cursor, not a secret
        return httpx.Response(
            200,
            json={
                "models": [
                    {"name": "models/gemini-embedding-001"},
                    {"name": "models/gemini-embedding-2"},
                ]
            },
        )

    report = await mod.run_verification(
        env={"SYSTEM_GEMINI_API_KEY": "AIzaFakePaginatedKey123456"},
        catalog_path=PROVIDER_CATALOG_PATH,
        pricing_path=PRICING_CATALOG_PATH,
        strict=False,
        transport=httpx.MockTransport(handler),
    )
    assert report.exit_code == 0
    assert len(seen_urls) == 2
    gem_result = next(r for r in report.provider_results if r.provider_id == "gemini")
    assert gem_result.status == "ok"
    assert gem_result.missing_models == []


@pytest.mark.unit
async def test_verify_catalog_openrouter_unions_embeddings_models() -> None:
    mod = _load_verify_module()
    provider_raw, _ = _load_raw_catalogs()
    or_chat = [
        {"id": m["model_id"]}
        for m in provider_raw["models"]
        if m["provider_id"] == "openrouter" and m["model_kind"] == "chat"
    ]
    or_embed = [
        {"id": m["model_id"]}
        for m in provider_raw["models"]
        if m["provider_id"] == "openrouter" and m["model_kind"] == "embedding"
    ]
    seen_paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_paths.append(request.url.path)
        if request.url.path.endswith("/embeddings/models"):
            return httpx.Response(200, json={"data": or_embed})
        return httpx.Response(200, json={"data": or_chat})

    report = await mod.run_verification(
        env={"SYSTEM_OPENROUTER_API_KEY": "sk-or-v1-fake-test-key-123456"},
        catalog_path=PROVIDER_CATALOG_PATH,
        pricing_path=PRICING_CATALOG_PATH,
        strict=False,
        transport=httpx.MockTransport(handler),
    )
    assert report.exit_code == 0
    assert seen_paths == ["/api/v1/models", "/api/v1/embeddings/models"]
    or_result = next(r for r in report.provider_results if r.provider_id == "openrouter")
    assert or_result.status == "ok"
    assert or_result.missing_models == []
