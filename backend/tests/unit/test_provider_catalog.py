from __future__ import annotations

import base64
import json
import secrets
from datetime import date
from decimal import Decimal

import pytest

from provena.core.config import (
    ModelRate,
    PricingCatalog,
    ProviderCatalog,
    Settings,
    check_banned_model_slug,
)
from provena.core.errors import NotFoundError, ProvenaValidationError
from provena.providers.catalog import CatalogService, load_catalog_service


def _make_settings(*, openrouter_key: str | None = None) -> Settings:
    return Settings(
        APP_ENV="test",
        DATABASE_URL="postgresql+asyncpg://u:p@localhost:5432/provena",
        DATABASE_URL_DIRECT="postgresql+asyncpg://u:p@localhost:5432/provena",
        STORAGE_BACKEND="local",
        LOCAL_STORAGE_PATH="data/storage",
        ASSET_URL_SIGNING_KEY="a" * 32,
        BYOK_KEK_KEYS=json.dumps({"v1": base64.b64encode(secrets.token_bytes(32)).decode("ascii")}),
        BYOK_ACTIVE_KEK_VERSION="v1",
        BYOK_FINGERPRINT_KEY="f" * 32,
        SYSTEM_OPENROUTER_API_KEY=openrouter_key,
    )


@pytest.mark.unit
def test_public_catalog_payload_exposes_metadata_with_zero_secrets() -> None:
    fake_system_val = "sk-or-v1-system-secret-never-expose-999"
    settings = _make_settings(openrouter_key=fake_system_val)
    service = load_catalog_service(settings)
    payload = service.to_public_payload()
    serialized = json.dumps(payload)

    assert fake_system_val not in serialized
    assert "auth_env_var" not in serialized
    assert "account_id_env_var" not in serialized
    assert "SYSTEM_OPENROUTER_API_KEY" not in serialized

    providers = {p["id"]: p for p in payload["providers"]}
    assert providers["openrouter"]["has_system_key"] is True
    assert providers["gemini"]["has_system_key"] is False
    assert "privacy_notice" in providers["openrouter"]
    assert payload["supported_indexed_embedding_dims"] == [768, 1024, 1536]
    assert payload["pricing_summary"]["currency"] == "USD"
    assert len(payload["models"]) > 0
    for model in payload["models"]:
        assert "verification_status" in model
        assert "verified_at" in model
        assert "max_request_tokens" in model
        assert "tpm_limit" in model

    with pytest.raises(NotFoundError):
        service.require_provider("does_not_exist")


@pytest.mark.unit
def test_role_and_fallback_validation_rules() -> None:
    settings = _make_settings()
    service = load_catalog_service(settings)

    # First catalog-listed vision model passes vision_parser
    vision_model = next(m for m in service.provider_catalog.models if m.supports_vision)
    service.validate_role_assignment(
        "vision_parser", vision_model.provider_id, vision_model.model_id
    )
    service.validate_fallback_item("vision", vision_model.provider_id, vision_model.model_id)

    # Non-vision chat model fails vision_parser
    non_vision = next(
        m
        for m in service.provider_catalog.models
        if m.model_kind == "chat" and not m.supports_vision
    )
    with pytest.raises(ProvenaValidationError):
        service.validate_role_assignment(
            "vision_parser", non_vision.provider_id, non_vision.model_id
        )
    with pytest.raises(ProvenaValidationError):
        service.validate_fallback_item("vision", non_vision.provider_id, non_vision.model_id)

    # Profiled embedding model passes embedding role
    emb_profile = service.provider_catalog.embedding_profiles[0]
    service.validate_role_assignment("embedding", emb_profile.provider_id, emb_profile.model_id)

    # Chat model fails embedding role
    with pytest.raises(ProvenaValidationError):
        service.validate_role_assignment("embedding", non_vision.provider_id, non_vision.model_id)

    # Un-profiled custom model fails embedding role
    with pytest.raises(ProvenaValidationError):
        service.validate_role_assignment("embedding", "custom_openai", "unprofiled-embed-model")

    # Custom BYOK-only provider allows non-banned custom slug for chat roles
    service.validate_role_assignment("final_synthesizer", "custom_openai", "my-custom-chat-model")
    service.validate_fallback_item("llm", "openai", "custom-paid-model")

    # Banned legacy slugs always rejected everywhere
    assert check_banned_model_slug("gemini", "gemini-2.5-flash") is not None
    with pytest.raises(ProvenaValidationError):
        service.validate_role_assignment("fast_router", "gemini", "gemini-2.5-flash")
    with pytest.raises(ProvenaValidationError):
        service.validate_role_assignment("fast_router", "custom_openai", "gemini-2.5-pro")

    # Unknown slug rejected on catalog-managed system-key provider
    with pytest.raises(ProvenaValidationError):
        service.validate_role_assignment("fast_router", "groq", "nonexistent-slug")


@pytest.mark.unit
def test_estimate_cost_usd_free_paid_and_unknown() -> None:
    settings = _make_settings()
    base = load_catalog_service(settings)
    free_model = base.provider_catalog.models[0]
    assert base.estimate_cost_usd(
        free_model.provider_id,
        free_model.model_id,
        input_tokens=1000,
        output_tokens=500,
    ) == Decimal("0.000000")
    assert (
        base.estimate_cost_usd(
            "custom_openai", "unknown-model", input_tokens=1000, output_tokens=500
        )
        is None
    )

    paid_pricing = PricingCatalog(
        schema_version="1.0.0",
        currency="USD",
        snapshot_date=date(2026, 12, 21),
        model_rates={
            "openai/unit-test-model": ModelRate(
                input_per_1m_usd=2.5,
                output_per_1m_usd=10.0,
                tier="paid",
                verification_status="public_listed",
                verified_at=date(2026, 12, 21),
            )
        },
        vision_page_rates={},
    )
    custom_service = CatalogService(
        provider_catalog=ProviderCatalog.model_validate(base.provider_catalog.model_dump()),
        pricing_catalog=paid_pricing,
        supported_indexed_embedding_dims=(768, 1024, 1536),
        system_key_present={},
    )
    # 1000 * 2.5 / 1M = 0.0025; 500 * 10 / 1M = 0.0050 -> total 0.007500
    assert custom_service.estimate_cost_usd(
        "openai", "unit-test-model", input_tokens=1000, output_tokens=500
    ) == Decimal("0.007500")
