from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from pydantic import SecretStr

from provena.core.config import (
    EmbeddingProfileConfig,
    ModelConfig,
    ModelRate,
    PricingCatalog,
    ProviderCatalog,
    ProviderConfig,
    Settings,
    VisionPageRate,
    check_banned_model_slug,
    load_pricing_catalog,
    load_provider_catalog,
)
from provena.core.errors import NotFoundError, ProvenaValidationError
from provena.db.models.provider import FALLBACK_ROLE_GROUPS, ROUTING_ROLES

_MAX_MODEL_ID_CHARS = 200
_ONE_MILLION = Decimal(1_000_000)
_USD_QUANT = Decimal("0.000001")

_ROLE_EXPECTED_KIND: dict[str, str] = {
    "vision_parser": "chat",
    "fast_router": "chat",
    "final_synthesizer": "chat",
    "embedding": "embedding",
    "reranker": "reranker",
    "eval_judge": "chat",
}
_GROUP_EXPECTED_KIND: dict[str, str] = {
    "llm": "chat",
    "vision": "chat",
    "embedding": "embedding",
    "reranker": "reranker",
}


def _env_value_is_present(settings: Settings, env_var: str | None) -> bool:
    if not env_var:
        return False
    val = getattr(settings, env_var, None)
    if isinstance(val, SecretStr):
        return bool(val.get_secret_value().strip())
    if isinstance(val, str):
        return bool(val.strip())
    return False


def _validate_model_id_syntax(model_id: str) -> str:
    cleaned = model_id.strip()
    if not cleaned:
        msg = "model_id must not be empty."
        raise ProvenaValidationError(msg)
    if len(cleaned) > _MAX_MODEL_ID_CHARS:
        msg = f"model_id must be at most {_MAX_MODEL_ID_CHARS} characters."
        raise ProvenaValidationError(msg)
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in cleaned):  # noqa: PLR2004
        msg = "model_id must not contain whitespace or control characters."
        raise ProvenaValidationError(msg)
    return cleaned


@dataclass(frozen=True)
class CatalogService:
    """Immutable externalized provider/model/pricing metadata accessor (zero secrets)."""

    provider_catalog: ProviderCatalog
    pricing_catalog: PricingCatalog
    supported_indexed_embedding_dims: tuple[int, ...]
    system_key_present: dict[str, bool]

    def get_provider(self, provider_id: str) -> ProviderConfig | None:
        cleaned = provider_id.strip()
        for provider in self.provider_catalog.providers:
            if provider.id == cleaned:
                return provider
        return None

    def require_provider(self, provider_id: str) -> ProviderConfig:
        provider = self.get_provider(provider_id)
        if provider is None:
            msg = f"Unknown provider '{provider_id}'."
            raise NotFoundError(msg)
        return provider

    def get_model(self, provider_id: str, model_id: str) -> ModelConfig | None:
        for model in self.provider_catalog.models:
            if model.provider_id == provider_id and model.model_id == model_id:
                return model
        return None

    def get_embedding_profile_by_model(
        self, provider_id: str, model_id: str
    ) -> EmbeddingProfileConfig | None:
        for profile in self.provider_catalog.embedding_profiles:
            if profile.provider_id == provider_id and profile.model_id == model_id:
                return profile
        return None

    def get_embedding_profile_by_space_key(self, space_key: str) -> EmbeddingProfileConfig | None:
        for profile in self.provider_catalog.embedding_profiles:
            if profile.space_key == space_key:
                return profile
        return None

    def default_embedding_profile(self) -> EmbeddingProfileConfig | None:
        default_ref = self.provider_catalog.default_routing.get("embedding")
        if default_ref is not None:
            found = self.get_embedding_profile_by_model(
                default_ref.provider_id, default_ref.model_id
            )
            if found is not None:
                return found
        for profile in self.provider_catalog.embedding_profiles:
            if profile.is_active_default:
                return profile
        return None

    def get_model_rate(self, provider_id: str, model_id: str) -> ModelRate | None:
        return self.pricing_catalog.model_rates.get(f"{provider_id}/{model_id}")

    def get_vision_page_rate(self, provider_id: str, model_id: str) -> VisionPageRate | None:
        return self.pricing_catalog.vision_page_rates.get(f"{provider_id}/{model_id}")

    def has_system_key(self, provider_id: str) -> bool:
        return self.system_key_present.get(provider_id, False)

    def estimate_cost_usd(
        self,
        provider_id: str,
        model_id: str,
        *,
        input_tokens: int,
        output_tokens: int,
    ) -> Decimal | None:
        """Estimate token cost in USD using externalized pricing_catalog.json (6dp)."""
        if input_tokens < 0 or output_tokens < 0:
            msg = "Token counts must be non-negative."
            raise ValueError(msg)
        rate = self.get_model_rate(provider_id, model_id)
        if rate is None:
            return None
        total = (
            Decimal(input_tokens) * Decimal(str(rate.input_per_1m_usd))
            + Decimal(output_tokens) * Decimal(str(rate.output_per_1m_usd))
        ) / _ONE_MILLION
        return total.quantize(_USD_QUANT, rounding=ROUND_HALF_UP)

    def _validate_catalog_model(
        self,
        *,
        provider: ProviderConfig,
        clean_model: str,
        expected_kind: str,
        require_vision: bool,
    ) -> None:
        model = self.get_model(provider.id, clean_model)
        if model is None:
            if provider.supports_byok and (
                provider.requires_custom_base_url or not provider.supports_system_key
            ):
                return
            msg = f"Model '{provider.id}/{clean_model}' is not available in provider catalog."
            raise ProvenaValidationError(msg)

        if not model.enabled:
            msg = f"Model '{provider.id}/{clean_model}' is disabled in provider catalog."
            raise ProvenaValidationError(msg)
        if model.model_kind != expected_kind:
            msg = (
                f"Model '{provider.id}/{clean_model}' has kind '{model.model_kind}', "
                f"expected '{expected_kind}'."
            )
            raise ProvenaValidationError(msg)
        if require_vision and not model.supports_vision:
            msg = f"Model '{provider.id}/{clean_model}' does not support vision inputs."
            raise ProvenaValidationError(msg)

    def _validate_candidate(
        self,
        *,
        provider_id: str,
        model_id: str,
        expected_kind: str,
        require_vision: bool,
        require_embedding_profile: bool,
    ) -> None:
        provider = self.get_provider(provider_id)
        if provider is None:
            msg = f"Unknown provider_id '{provider_id}'."
            raise ProvenaValidationError(msg)
        clean_model = _validate_model_id_syntax(model_id)

        banned = check_banned_model_slug(provider.id, clean_model)
        if banned is not None:
            raise ProvenaValidationError(banned)

        if require_embedding_profile:
            profile = self.get_embedding_profile_by_model(provider.id, clean_model)
            if profile is None or not profile.enabled:
                msg = (
                    f"Model '{provider.id}/{clean_model}' does not match an enabled "
                    "catalog embedding profile."
                )
                raise ProvenaValidationError(msg)
            if profile.indexed_dims not in self.supported_indexed_embedding_dims:
                msg = (
                    f"Embedding profile '{profile.space_key}' dims {profile.indexed_dims} "
                    "are not indexed in this deployment."
                )
                raise ProvenaValidationError(msg)
            return

        self._validate_catalog_model(
            provider=provider,
            clean_model=clean_model,
            expected_kind=expected_kind,
            require_vision=require_vision,
        )

    def validate_role_assignment(self, role: str, provider_id: str, model_id: str) -> None:
        if role not in ROUTING_ROLES:
            msg = f"Invalid routing role '{role}'."
            raise ProvenaValidationError(msg)
        self._validate_candidate(
            provider_id=provider_id,
            model_id=model_id,
            expected_kind=_ROLE_EXPECTED_KIND[role],
            require_vision=(role == "vision_parser"),
            require_embedding_profile=(role == "embedding"),
        )

    def validate_fallback_item(self, role_group: str, provider_id: str, model_id: str) -> None:
        if role_group not in FALLBACK_ROLE_GROUPS:
            msg = f"Invalid fallback role_group '{role_group}'."
            raise ProvenaValidationError(msg)
        self._validate_candidate(
            provider_id=provider_id,
            model_id=model_id,
            expected_kind=_GROUP_EXPECTED_KIND[role_group],
            require_vision=(role_group == "vision"),
            require_embedding_profile=(role_group == "embedding"),
        )

    def privacy_notices(self) -> tuple[str, ...]:
        seen: dict[str, None] = {}
        for provider in self.provider_catalog.providers:
            if provider.privacy_tier == "free_tier_logs_prompts" and provider.privacy_notice:
                seen.setdefault(provider.privacy_notice, None)
        return tuple(seen.keys())

    def to_public_payload(self) -> dict[str, Any]:
        """Serialize public catalog metadata with zero env var names or secrets."""
        providers_out = [
            {
                "id": p.id,
                "display_name": p.display_name,
                "adapter_kind": p.adapter_kind,
                "base_url": p.base_url,
                "supports_byok": p.supports_byok,
                "supports_system_key": p.supports_system_key,
                "has_system_key": self.has_system_key(p.id),
                "supports_data_collection_deny": p.supports_data_collection_deny,
                "requires_custom_base_url": p.requires_custom_base_url,
                "privacy_tier": p.privacy_tier,
                "privacy_notice": p.privacy_notice,
            }
            for p in self.provider_catalog.providers
        ]
        models_out = [m.model_dump(mode="json") for m in self.provider_catalog.models]
        profiles_out = [
            ep.model_dump(mode="json") for ep in self.provider_catalog.embedding_profiles
        ]
        pricing_summary = {
            "currency": self.pricing_catalog.currency,
            "snapshot_date": self.pricing_catalog.snapshot_date.isoformat(),
            "model_rates": {
                k: v.model_dump(mode="json") for k, v in self.pricing_catalog.model_rates.items()
            },
            "vision_page_rates": {
                k: v.model_dump(mode="json")
                for k, v in self.pricing_catalog.vision_page_rates.items()
            },
        }
        return {
            "providers": providers_out,
            "models": models_out,
            "embedding_profiles": profiles_out,
            "supported_indexed_embedding_dims": list(self.supported_indexed_embedding_dims),
            "pricing_summary": pricing_summary,
        }


def load_catalog_service(settings: Settings) -> CatalogService:
    """Load and validate externalized provider & pricing catalogs from Settings paths."""
    dims = tuple(settings.SUPPORTED_INDEXED_EMBEDDING_DIMS)
    provider_catalog = load_provider_catalog(
        settings.PROVIDER_CATALOG_PATH,
        pricing_path=settings.PRICING_CATALOG_PATH,
        supported_indexed_embedding_dims=dims,
    )
    pricing_catalog = load_pricing_catalog(settings.PRICING_CATALOG_PATH)
    system_key_present = {
        p.id: _env_value_is_present(settings, p.auth_env_var) for p in provider_catalog.providers
    }
    return CatalogService(
        provider_catalog=provider_catalog,
        pricing_catalog=pricing_catalog,
        supported_indexed_embedding_dims=dims,
        system_key_present=system_key_present,
    )
