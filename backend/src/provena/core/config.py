from __future__ import annotations

import base64
import binascii
import json
import re
import warnings
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any, Literal
from urllib.parse import urlparse

from jsonschema import Draft202012Validator
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

if TYPE_CHECKING:
    from collections.abc import Sequence

DEFAULT_INDEXED_EMBEDDING_DIMS: tuple[int, ...] = (768, 1024, 1536)
MAX_HALFVEC_HNSW_DIMS = 4000
MIN_SIGNING_KEY_BYTES = 32
AES_256_KEY_BYTES = 32

VerificationStatus = Literal["public_listed", "account_verified", "candidate_unverified"]
NormalizationMode = Literal["native", "l2_manual"]
ModelKind = Literal["chat", "embedding", "reranker"]
AuthHeaderMode = Literal["bearer", "x_goog_api_key", "x_api_key_anthropic"]
PrivacyTier = Literal[
    "free_tier_logs_prompts",
    "paid_byok_provider_terms",
    "custom_endpoint_user_managed",
]

_GLOBAL_BANNED_SLUG_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?:^|/)gemini-2\.5(?:[-:/]|$)", re.IGNORECASE),
)

_GROQ_RETIRED_LLAMA_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?:^|/)llama[-_]?3(?:\.[13])?(?:[-_]|$)", re.IGNORECASE),
    re.compile(r"(?:^|/)llama[-_]?4(?:[-_]|$)", re.IGNORECASE),
    re.compile(r"meta-llama/", re.IGNORECASE),
)

_CATALOG_MODEL_REF_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["provider_id", "model_id"],
    "additionalProperties": False,
    "properties": {
        "provider_id": {"type": "string", "minLength": 1},
        "model_id": {"type": "string", "minLength": 1},
    },
}

PROVIDER_CATALOG_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "required": [
        "schema_version",
        "snapshot_date",
        "providers",
        "models",
        "embedding_profiles",
        "default_routing",
        "default_fallbacks",
    ],
    "additionalProperties": True,
    "properties": {
        "schema_version": {"type": "string", "minLength": 1},
        "snapshot_date": {"type": "string", "pattern": r"^\d{4}-\d{2}-\d{2}$"},
        "notes": {"type": "string"},
        "providers": {
            "type": "array",
            "minItems": 1,
            "items": {
                "type": "object",
                "required": [
                    "id",
                    "display_name",
                    "adapter_kind",
                    "base_url",
                    "models_path",
                    "auth_header_mode",
                    "auth_env_var",
                    "supports_byok",
                    "supports_system_key",
                    "supports_data_collection_deny",
                    "requires_custom_base_url",
                    "privacy_tier",
                    "privacy_notice",
                ],
                "additionalProperties": True,
                "properties": {
                    "id": {"type": "string", "minLength": 1},
                    "display_name": {"type": "string", "minLength": 1},
                    "adapter_kind": {"type": "string", "minLength": 1},
                    "base_url": {"type": ["string", "null"], "minLength": 1},
                    "models_path": {"type": ["string", "null"], "minLength": 1},
                    "auth_header_mode": {
                        "type": "string",
                        "enum": ["bearer", "x_goog_api_key", "x_api_key_anthropic"],
                    },
                    "auth_env_var": {"type": ["string", "null"], "minLength": 1},
                    "account_id_env_var": {"type": ["string", "null"], "minLength": 1},
                    "supports_byok": {"type": "boolean"},
                    "supports_system_key": {"type": "boolean"},
                    "supports_data_collection_deny": {"type": "boolean"},
                    "requires_custom_base_url": {"type": "boolean"},
                    "privacy_tier": {
                        "type": "string",
                        "enum": [
                            "free_tier_logs_prompts",
                            "paid_byok_provider_terms",
                            "custom_endpoint_user_managed",
                        ],
                    },
                    "privacy_notice": {"type": "string", "minLength": 1},
                },
            },
        },
        "models": {
            "type": "array",
            "minItems": 1,
            "items": {
                "type": "object",
                "required": [
                    "provider_id",
                    "model_id",
                    "model_kind",
                    "verification_status",
                    "verified_at",
                    "enabled",
                    "is_free_tier",
                    "supports_vision",
                    "supports_tools",
                    "supports_structured_output",
                    "supports_thought_signature",
                    "thinking_param_mode",
                    "max_request_tokens",
                    "tpm_limit",
                    "privacy_tier",
                    "privacy_notice",
                ],
                "additionalProperties": True,
                "properties": {
                    "provider_id": {"type": "string", "minLength": 1},
                    "model_id": {"type": "string", "minLength": 1},
                    "model_kind": {"type": "string", "enum": ["chat", "embedding", "reranker"]},
                    "verification_status": {
                        "type": "string",
                        "enum": ["public_listed", "account_verified", "candidate_unverified"],
                    },
                    "verified_at": {
                        "type": ["string", "null"],
                        "pattern": r"^\d{4}-\d{2}-\d{2}$",
                    },
                    "verification_note": {"type": "string"},
                    "enabled": {"type": "boolean"},
                    "is_free_tier": {"type": "boolean"},
                    "supports_vision": {"type": "boolean"},
                    "supports_tools": {"type": "boolean"},
                    "supports_structured_output": {"type": "boolean"},
                    "supports_thought_signature": {"type": "boolean"},
                    "thinking_param_mode": {"type": "string", "minLength": 1},
                    "max_request_tokens": {"type": "integer", "minimum": 1},
                    "tpm_limit": {"type": ["integer", "null"], "minimum": 1},
                    "rpm_limit": {"type": ["integer", "null"], "minimum": 1},
                    "rpd_limit": {"type": ["integer", "null"], "minimum": 1},
                    "tpd_limit": {"type": ["integer", "null"], "minimum": 1},
                    "max_images_per_request": {"type": ["integer", "null"], "minimum": 1},
                    "image_token_estimate": {"type": ["integer", "null"], "minimum": 1},
                    "is_preview": {"type": "boolean"},
                    "privacy_tier": {
                        "type": "string",
                        "enum": [
                            "free_tier_logs_prompts",
                            "paid_byok_provider_terms",
                            "custom_endpoint_user_managed",
                        ],
                    },
                    "privacy_notice": {"type": "string", "minLength": 1},
                    "notes": {"type": "string"},
                },
            },
        },
        "embedding_profiles": {
            "type": "array",
            "minItems": 1,
            "items": {
                "type": "object",
                "required": [
                    "space_key",
                    "provider_id",
                    "model_id",
                    "native_dims",
                    "indexed_dims",
                    "mrl_truncate_to",
                    "normalization_mode",
                    "is_active_default",
                    "enabled",
                    "verification_status",
                    "verified_at",
                ],
                "additionalProperties": True,
                "properties": {
                    "space_key": {"type": "string", "minLength": 1},
                    "provider_id": {"type": "string", "minLength": 1},
                    "model_id": {"type": "string", "minLength": 1},
                    "native_dims": {"type": "integer", "minimum": 1},
                    "indexed_dims": {"type": "integer", "minimum": 1},
                    "mrl_truncate_to": {"type": ["integer", "null"], "minimum": 1},
                    "normalization_mode": {"type": "string", "enum": ["native", "l2_manual"]},
                    "batch_size": {"type": "integer", "minimum": 1},
                    "is_active_default": {"type": "boolean"},
                    "enabled": {"type": "boolean"},
                    "verification_status": {
                        "type": "string",
                        "enum": ["public_listed", "account_verified", "candidate_unverified"],
                    },
                    "verified_at": {
                        "type": ["string", "null"],
                        "pattern": r"^\d{4}-\d{2}-\d{2}$",
                    },
                    "notes": {"type": "string"},
                },
            },
        },
        "default_routing": {
            "type": "object",
            "required": [
                "vision_parser",
                "fast_router",
                "final_synthesizer",
                "embedding",
                "reranker",
                "eval_judge",
            ],
            "additionalProperties": False,
            "properties": {
                "vision_parser": {"oneOf": [_CATALOG_MODEL_REF_SCHEMA, {"type": "null"}]},
                "fast_router": {"oneOf": [_CATALOG_MODEL_REF_SCHEMA, {"type": "null"}]},
                "final_synthesizer": {"oneOf": [_CATALOG_MODEL_REF_SCHEMA, {"type": "null"}]},
                "embedding": {"oneOf": [_CATALOG_MODEL_REF_SCHEMA, {"type": "null"}]},
                "reranker": {"oneOf": [_CATALOG_MODEL_REF_SCHEMA, {"type": "null"}]},
                "eval_judge": {"oneOf": [_CATALOG_MODEL_REF_SCHEMA, {"type": "null"}]},
            },
        },
        "default_fallbacks": {
            "type": "object",
            "required": ["vision", "llm", "fast", "embedding", "reranker"],
            "additionalProperties": False,
            "properties": {
                "vision": {"type": "array", "items": _CATALOG_MODEL_REF_SCHEMA},
                "llm": {"type": "array", "items": _CATALOG_MODEL_REF_SCHEMA},
                "fast": {"type": "array", "items": _CATALOG_MODEL_REF_SCHEMA},
                "embedding": {"type": "array", "items": _CATALOG_MODEL_REF_SCHEMA},
                "reranker": {"type": "array", "items": _CATALOG_MODEL_REF_SCHEMA},
            },
        },
    },
}

PRICING_CATALOG_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "required": [
        "schema_version",
        "currency",
        "snapshot_date",
        "model_rates",
        "vision_page_rates",
    ],
    "additionalProperties": True,
    "properties": {
        "schema_version": {"type": "string", "minLength": 1},
        "currency": {"type": "string", "minLength": 3, "maxLength": 3},
        "snapshot_date": {"type": "string", "pattern": r"^\d{4}-\d{2}-\d{2}$"},
        "notes": {"type": "string"},
        "model_rates": {
            "type": "object",
            "additionalProperties": {
                "type": "object",
                "required": [
                    "input_per_1m_usd",
                    "output_per_1m_usd",
                    "tier",
                    "verification_status",
                    "verified_at",
                ],
                "additionalProperties": True,
                "properties": {
                    "input_per_1m_usd": {"type": "number", "minimum": 0},
                    "output_per_1m_usd": {"type": "number", "minimum": 0},
                    "tier": {"type": "string", "enum": ["free", "paid", "trial"]},
                    "verification_status": {
                        "type": "string",
                        "enum": ["public_listed", "account_verified", "candidate_unverified"],
                    },
                    "verified_at": {
                        "type": ["string", "null"],
                        "pattern": r"^\d{4}-\d{2}-\d{2}$",
                    },
                },
            },
        },
        "vision_page_rates": {
            "type": "object",
            "additionalProperties": {
                "type": "object",
                "required": ["per_page_usd", "tier"],
                "additionalProperties": True,
                "properties": {
                    "per_page_usd": {"type": "number", "minimum": 0},
                    "tier": {"type": "string", "enum": ["free", "paid", "trial"]},
                },
            },
        },
    },
}


class ModelRef(BaseModel):
    model_config = ConfigDict(frozen=True)

    provider_id: str
    model_id: str


class ProviderConfig(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    display_name: str
    adapter_kind: str
    base_url: str | None
    models_path: str | None
    auth_header_mode: AuthHeaderMode
    auth_env_var: str | None
    account_id_env_var: str | None = None
    supports_byok: bool
    supports_system_key: bool
    supports_data_collection_deny: bool
    requires_custom_base_url: bool
    privacy_tier: PrivacyTier
    privacy_notice: str


class ModelConfig(BaseModel):
    model_config = ConfigDict(frozen=True)

    provider_id: str
    model_id: str
    model_kind: ModelKind
    verification_status: VerificationStatus
    verified_at: date | None
    verification_note: str | None = None
    enabled: bool
    is_free_tier: bool
    supports_vision: bool
    supports_tools: bool
    supports_structured_output: bool
    supports_thought_signature: bool
    thinking_param_mode: str
    max_request_tokens: int
    tpm_limit: int | None
    rpm_limit: int | None = None
    rpd_limit: int | None = None
    tpd_limit: int | None = None
    max_images_per_request: int | None = None
    image_token_estimate: int | None = None
    is_preview: bool = False
    privacy_tier: PrivacyTier
    privacy_notice: str
    notes: str | None = None


class EmbeddingProfileConfig(BaseModel):
    model_config = ConfigDict(frozen=True)

    space_key: str
    provider_id: str
    model_id: str
    native_dims: int
    indexed_dims: int
    mrl_truncate_to: int | None
    normalization_mode: NormalizationMode
    batch_size: int = 16
    is_active_default: bool
    enabled: bool
    verification_status: VerificationStatus
    verified_at: date | None
    notes: str | None = None


class ProviderCatalog(BaseModel):
    model_config = ConfigDict(frozen=True)

    schema_version: str
    snapshot_date: date
    notes: str | None = None
    providers: tuple[ProviderConfig, ...]
    models: tuple[ModelConfig, ...]
    embedding_profiles: tuple[EmbeddingProfileConfig, ...]
    default_routing: dict[str, ModelRef | None]
    default_fallbacks: dict[str, tuple[ModelRef, ...]]


class ModelRate(BaseModel):
    model_config = ConfigDict(frozen=True)

    input_per_1m_usd: float
    output_per_1m_usd: float
    tier: Literal["free", "paid", "trial"]
    verification_status: VerificationStatus
    verified_at: date | None


class VisionPageRate(BaseModel):
    model_config = ConfigDict(frozen=True)

    per_page_usd: float
    tier: Literal["free", "paid", "trial"]


class PricingCatalog(BaseModel):
    model_config = ConfigDict(frozen=True)

    schema_version: str
    currency: str
    snapshot_date: date
    notes: str | None = None
    model_rates: dict[str, ModelRate]
    vision_page_rates: dict[str, VisionPageRate]


def _empty_to_none(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, str):
        stripped = value.strip()
        return stripped or None
    return value


def _parse_int_list(value: Any) -> list[int]:
    parsed: Any
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError as exc:
            msg = "SUPPORTED_INDEXED_EMBEDDING_DIMS must be a valid JSON integer array."
            raise ValueError(msg) from exc
    elif isinstance(value, (list, tuple)):
        parsed = list(value)
    else:
        msg = "SUPPORTED_INDEXED_EMBEDDING_DIMS must be a JSON integer array."
        raise ValueError(msg)  # noqa: TRY004 — Pydantic v2 wraps ValueError only

    if not isinstance(parsed, list) or not parsed:
        msg = "SUPPORTED_INDEXED_EMBEDDING_DIMS must be a non-empty list of positive integers."
        raise ValueError(msg)

    dims: list[int] = []
    seen: set[int] = set()
    for item in parsed:
        if isinstance(item, bool) or not isinstance(item, int):
            msg = "SUPPORTED_INDEXED_EMBEDDING_DIMS entries must be integers (not booleans)."
            raise ValueError(msg)  # noqa: TRY004 — Pydantic v2 wraps ValueError only
        if item <= 0 or item > MAX_HALFVEC_HNSW_DIMS:
            msg = (
                f"Embedding dim {item} is out of range; every dim must satisfy "
                f"1 <= dim <= {MAX_HALFVEC_HNSW_DIMS}."
            )
            raise ValueError(msg)
        if item in seen:
            msg = f"SUPPORTED_INDEXED_EMBEDDING_DIMS contains duplicate dimension {item}."
            raise ValueError(msg)
        seen.add(item)
        dims.append(item)
    return dims


def _decode_kek_entry(version: Any, raw_key: Any) -> tuple[str, SecretStr]:
    if not isinstance(version, str) or not version.strip():
        msg = "BYOK_KEK_KEYS version labels must be non-empty strings."
        raise ValueError(msg)
    key_text = raw_key.get_secret_value() if isinstance(raw_key, SecretStr) else raw_key
    if not isinstance(key_text, str) or not key_text.strip():
        msg = f"BYOK_KEK_KEYS entry '{version}' must be a non-empty base64 string."
        raise ValueError(msg)
    try:
        decoded = base64.b64decode(key_text, validate=True)
    except (binascii.Error, ValueError) as exc:
        msg = f"BYOK_KEK_KEYS entry '{version}' is not valid base64."
        raise ValueError(msg) from exc
    if len(decoded) != AES_256_KEY_BYTES:
        msg = (
            f"BYOK_KEK_KEYS entry '{version}' must decode to exactly "
            f"{AES_256_KEY_BYTES} bytes (got {len(decoded)})."
        )
        raise ValueError(msg)
    return version.strip(), SecretStr(key_text)


def _parse_kek_keyring(value: Any) -> dict[str, SecretStr]:
    raw_dict: Any
    if isinstance(value, str):
        if not value.strip():
            msg = "BYOK_KEK_KEYS must not be empty."
            raise ValueError(msg)
        try:
            raw_dict = json.loads(value)
        except json.JSONDecodeError as exc:
            # Never echo raw JSON input since it may contain key material.
            msg = "BYOK_KEK_KEYS must be valid JSON mapping version -> base64 32-byte key."
            raise ValueError(msg) from exc
    elif isinstance(value, dict):
        raw_dict = value
    else:
        msg = "BYOK_KEK_KEYS must be a JSON object mapping version -> base64 32-byte key."
        raise ValueError(msg)  # noqa: TRY004 — Pydantic v2 wraps ValueError only

    if not isinstance(raw_dict, dict) or not raw_dict:
        msg = "BYOK_KEK_KEYS must be a non-empty JSON object."
        raise ValueError(msg)

    keyring: dict[str, SecretStr] = {}
    for version, raw_key in raw_dict.items():
        clean_version, secret = _decode_kek_entry(version, raw_key)
        keyring[clean_version] = secret
    return keyring


def _is_valid_http_origin(value: str) -> bool:
    parsed = urlparse(value)
    return parsed.scheme in {"http", "https"} and bool(parsed.hostname)


class Settings(BaseSettings):
    """Fail-fast backend runtime configuration covering all 74 backend vars in §4.2."""

    model_config = SettingsConfigDict(
        env_file=None,
        case_sensitive=True,
        extra="ignore",
        hide_input_in_errors=True,
    )

    # --- App & Origins ---
    APP_ENV: Literal["development", "staging", "production", "test"] = "development"
    PUBLIC_FRONTEND_ORIGIN: str = "http://localhost:3000"
    PUBLIC_BACKEND_ORIGIN: str = "http://localhost:8000"
    INTERNAL_WAKEUP_TOKEN: SecretStr | None = None

    # --- Database ---
    DATABASE_URL: SecretStr
    DATABASE_URL_DIRECT: SecretStr
    DB_POOL_MODE: Literal["direct", "pgbouncer"] = "direct"
    DB_SSL_MODE: Literal["disable", "require"] = "disable"
    SUPPORTED_INDEXED_EMBEDDING_DIMS: Annotated[list[int], NoDecode] = Field(
        default_factory=lambda: list(DEFAULT_INDEXED_EMBEDDING_DIMS)
    )
    HNSW_MAX_SCAN_TUPLES: int = Field(default=20000, ge=100, le=1_000_000)

    # --- Storage & Upload ---
    STORAGE_BACKEND: Literal["local", "s3"] = "local"
    LOCAL_STORAGE_PATH: str | None = "/data/storage"
    ASSET_URL_SIGNING_KEY: SecretStr | None = None
    S3_ENDPOINT_URL: str | None = None
    S3_ADDRESSING_STYLE: Literal["path", "virtual"] = "path"
    S3_BUCKET: str | None = None
    S3_REGION: str | None = None
    S3_ACCESS_KEY_ID: SecretStr | None = None
    S3_SECRET_ACCESS_KEY: SecretStr | None = None
    UPLOAD_STRATEGY: Literal["direct_backend", "presigned_s3"] = "direct_backend"
    PRESIGN_EXPIRES_SECONDS: int = Field(default=900, ge=60, le=86_400)

    # --- Auth & Sessions ---
    AUTH_TRANSPORT: Literal["cookie", "bearer"] = "cookie"
    COOKIE_DOMAIN: str | None = None
    COOKIE_SECURE: bool = False
    SESSION_TTL_HOURS: int = Field(default=168, ge=1, le=8_760)
    ANON_SESSION_RETENTION_DAYS: int = Field(default=14, ge=1, le=365)
    TRUSTED_PROXY_COUNT: int = Field(default=0, ge=0, le=10)
    ARGON2_MEMORY_COST_KIB: int = Field(default=65536, ge=8192, le=1_048_576)
    ARGON2_TIME_COST: int = Field(default=3, ge=1, le=20)
    ARGON2_PARALLELISM: int = Field(default=4, ge=1, le=16)

    # --- BYOK Security ---
    BYOK_KEK_KEYS: Annotated[dict[str, SecretStr], NoDecode]
    BYOK_ACTIVE_KEK_VERSION: str
    BYOK_FINGERPRINT_KEY: SecretStr
    ALLOW_PRIVATE_CUSTOM_ENDPOINTS: bool = False
    ALLOW_HTTP_CUSTOM_ENDPOINTS: bool = False

    # --- Jobs & PDF Safety ---
    JOB_RUNNER_MODE: Literal["inprocess_db", "worker_db"] = "inprocess_db"
    WEB_CONCURRENCY: int = Field(default=1, ge=1, le=64)
    MAX_CONCURRENT_INGEST_JOBS: int = Field(default=1, ge=1, le=32)
    JOB_LEASE_SECONDS: int = Field(default=120, ge=15, le=3600)
    JOB_HEARTBEAT_SECONDS: int = Field(default=20, ge=5, le=600)
    PDF_ISOLATION_MODE: Literal["subprocess", "locked"] = "subprocess"
    EXPORT_PDF_TIMEOUT_SECONDS: int = Field(default=45, ge=5, le=300)
    REDIS_URL: SecretStr | None = None

    # --- Ingestion Limits ---
    MAX_UPLOAD_SIZE_MB: int = Field(default=50, ge=1, le=500)
    MAX_FILES_PER_BATCH: int = Field(default=10, ge=1, le=100)
    MAX_TOTAL_PAGES_PER_DOC: int = Field(default=200, ge=1, le=2000)
    MAX_VISION_PAGES_PER_JOB: int = Field(default=40, ge=1, le=500)
    VISION_MAX_IMAGE_DIM_PX: int = Field(default=1600, ge=256, le=4096)
    VISION_RPM_PACING_MS: int = Field(default=4500, ge=0, le=60_000)
    BIJOY_DETECTION_MODE: Literal["vision_fallback", "converter_hook"] = "vision_fallback"
    BIJOY_CONVERTER_HOOK_ENABLED: bool = False

    # --- Demo & Turnstile ---
    DEMO_RATE_LIMIT_SESSION_PER_HOUR: int = Field(default=60, ge=1, le=100_000)
    DEMO_RATE_LIMIT_IP_PER_HOUR: int = Field(default=120, ge=1, le=100_000)
    DEMO_GLOBAL_DAILY_QUERIES: int = Field(default=5000, ge=1, le=1_000_000)
    DEMO_GLOBAL_DAILY_TOKENS: int = Field(default=2_000_000, ge=1, le=100_000_000)
    DEMO_MAX_CONCURRENT_PER_SESSION: int = Field(default=2, ge=1, le=50)
    DEMO_MAX_CONCURRENT_GLOBAL: int = Field(default=10, ge=1, le=500)
    DEMO_MAX_PROMPT_CHARS: int = Field(default=1500, ge=50, le=20_000)
    DEMO_MAX_HOPS: int = Field(default=2, ge=1, le=5)
    DEMO_MAX_OUTPUT_TOKENS: int = Field(default=1200, ge=64, le=16_384)
    DEMO_CACHE_TTL_SECONDS: int = Field(default=86_400, ge=60, le=2_592_000)
    TURNSTILE_MODE: Literal["off", "optional"] = "off"
    TURNSTILE_SITE_KEY: str | None = None
    TURNSTILE_SECRET_KEY: SecretStr | None = None

    # --- AI Catalog & System Keys ---
    PROVIDER_CATALOG_PATH: str = "config/provider_catalog.json"
    PRICING_CATALOG_PATH: str = "config/pricing_catalog.json"
    SYSTEM_GEMINI_API_KEY: SecretStr | None = None
    SYSTEM_OPENROUTER_API_KEY: SecretStr | None = None
    SYSTEM_GROQ_API_KEY: SecretStr | None = None
    SYSTEM_CF_ACCOUNT_ID: str | None = None
    SYSTEM_CF_API_TOKEN: SecretStr | None = None
    SYSTEM_JINA_API_KEY: SecretStr | None = None
    SYSTEM_COHERE_API_KEY: SecretStr | None = None
    OPENROUTER_DATA_COLLECTION_DENY: bool = False

    # --- Retrieval Defaults ---
    RETRIEVAL_RRF_K: int = Field(default=60, ge=1, le=1000)
    RETRIEVAL_WEIGHT_SEMANTIC: float = Field(default=1.0, ge=0.0, le=100.0)
    RETRIEVAL_WEIGHT_FTS: float = Field(default=1.0, ge=0.0, le=100.0)
    RETRIEVAL_WEIGHT_EXACT_CODE: float = Field(default=1.5, ge=0.0, le=100.0)
    RETRIEVAL_DIVERSITY_MAX_PER_DOC: int = Field(default=2, ge=1, le=100)
    RETRIEVAL_CANDIDATE_POOL_SIZE: int = Field(default=50, ge=1, le=1000)

    @field_validator(
        "INTERNAL_WAKEUP_TOKEN",
        "LOCAL_STORAGE_PATH",
        "ASSET_URL_SIGNING_KEY",
        "S3_ENDPOINT_URL",
        "S3_BUCKET",
        "S3_REGION",
        "S3_ACCESS_KEY_ID",
        "S3_SECRET_ACCESS_KEY",
        "COOKIE_DOMAIN",
        "REDIS_URL",
        "TURNSTILE_SITE_KEY",
        "TURNSTILE_SECRET_KEY",
        "SYSTEM_GEMINI_API_KEY",
        "SYSTEM_OPENROUTER_API_KEY",
        "SYSTEM_GROQ_API_KEY",
        "SYSTEM_CF_ACCOUNT_ID",
        "SYSTEM_CF_API_TOKEN",
        "SYSTEM_JINA_API_KEY",
        "SYSTEM_COHERE_API_KEY",
        mode="before",
    )
    @classmethod
    def _normalize_optional_blank(cls, value: Any) -> Any:
        return _empty_to_none(value)

    @field_validator("SUPPORTED_INDEXED_EMBEDDING_DIMS", mode="before")
    @classmethod
    def _validate_dims(cls, value: Any) -> list[int]:
        return _parse_int_list(value)

    @field_validator("BYOK_KEK_KEYS", mode="before")
    @classmethod
    def _validate_kek_keys(cls, value: Any) -> dict[str, SecretStr]:
        return _parse_kek_keyring(value)

    @field_validator("BYOK_FINGERPRINT_KEY")
    @classmethod
    def _validate_fingerprint_key(cls, value: SecretStr) -> SecretStr:
        raw = value.get_secret_value().strip()
        if len(raw.encode("utf-8")) < MIN_SIGNING_KEY_BYTES:
            msg = f"BYOK_FINGERPRINT_KEY must be at least {MIN_SIGNING_KEY_BYTES} bytes."
            raise ValueError(msg)
        return SecretStr(raw)

    @field_validator("BYOK_ACTIVE_KEK_VERSION")
    @classmethod
    def _validate_active_kek_non_empty(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            msg = "BYOK_ACTIVE_KEK_VERSION must not be empty."
            raise ValueError(msg)
        return stripped

    @field_validator("PUBLIC_BACKEND_ORIGIN")
    @classmethod
    def _validate_backend_origin(cls, value: str) -> str:
        stripped = value.strip()
        if not _is_valid_http_origin(stripped):
            msg = "PUBLIC_BACKEND_ORIGIN must be a valid http:// or https:// origin."
            raise ValueError(msg)
        return stripped

    @model_validator(mode="after")
    def _validate_cross_field_invariants(self) -> Settings:
        self._validate_kek_and_origins()
        self._validate_storage_and_upload()
        self._validate_jobs_and_argon2()
        self._validate_production_flags()
        return self

    def _validate_kek_and_origins(self) -> None:
        if self.BYOK_ACTIVE_KEK_VERSION not in self.BYOK_KEK_KEYS:
            msg = (
                f"BYOK_ACTIVE_KEK_VERSION '{self.BYOK_ACTIVE_KEK_VERSION}' "
                "is not present in BYOK_KEK_KEYS."
            )
            raise ValueError(msg)
        frontend_origin = self.PUBLIC_FRONTEND_ORIGIN.strip()
        if frontend_origin == "*":
            if self.APP_ENV == "production":
                msg = "PUBLIC_FRONTEND_ORIGIN must not be '*' in production."
                raise ValueError(msg)
        elif not _is_valid_http_origin(frontend_origin):
            msg = "PUBLIC_FRONTEND_ORIGIN must be a valid http:// or https:// origin."
            raise ValueError(msg)

    def _validate_storage_and_upload(self) -> None:
        if self.UPLOAD_STRATEGY == "presigned_s3" and self.STORAGE_BACKEND != "s3":
            msg = "UPLOAD_STRATEGY='presigned_s3' requires STORAGE_BACKEND='s3'."
            raise ValueError(msg)

        if self.STORAGE_BACKEND == "local":
            if self.ASSET_URL_SIGNING_KEY is None:
                msg = "ASSET_URL_SIGNING_KEY (32B+) is required when STORAGE_BACKEND='local'."
                raise ValueError(msg)
            key_bytes = self.ASSET_URL_SIGNING_KEY.get_secret_value().strip().encode("utf-8")
            if len(key_bytes) < MIN_SIGNING_KEY_BYTES:
                msg = (
                    f"ASSET_URL_SIGNING_KEY must be at least {MIN_SIGNING_KEY_BYTES} bytes "
                    "when STORAGE_BACKEND='local'."
                )
                raise ValueError(msg)
            if not self.LOCAL_STORAGE_PATH:
                msg = "LOCAL_STORAGE_PATH is required when STORAGE_BACKEND='local'."
                raise ValueError(msg)
        else:
            missing = [
                name
                for name, val in (
                    ("S3_ENDPOINT_URL", self.S3_ENDPOINT_URL),
                    ("S3_BUCKET", self.S3_BUCKET),
                    ("S3_REGION", self.S3_REGION),
                    ("S3_ACCESS_KEY_ID", self.S3_ACCESS_KEY_ID),
                    ("S3_SECRET_ACCESS_KEY", self.S3_SECRET_ACCESS_KEY),
                )
                if val is None
            ]
            if missing:
                msg = f"Missing required S3 settings for STORAGE_BACKEND='s3': {', '.join(missing)}"
                raise ValueError(msg)
            if self.S3_ENDPOINT_URL and not _is_valid_http_origin(self.S3_ENDPOINT_URL):
                msg = "S3_ENDPOINT_URL must be a valid http:// or https:// URL."
                raise ValueError(msg)

    def _validate_jobs_and_argon2(self) -> None:
        if self.JOB_RUNNER_MODE == "inprocess_db" and self.WEB_CONCURRENCY > 1:
            msg = (
                "WEB_CONCURRENCY > 1 is forbidden when JOB_RUNNER_MODE='inprocess_db'; "
                "lock --workers 1 or switch to JOB_RUNNER_MODE='worker_db'."
            )
            raise ValueError(msg)
        if self.JOB_RUNNER_MODE == "inprocess_db" and self.MAX_CONCURRENT_INGEST_JOBS > 1:
            msg = "MAX_CONCURRENT_INGEST_JOBS must be 1 when JOB_RUNNER_MODE='inprocess_db'."
            raise ValueError(msg)
        if self.JOB_HEARTBEAT_SECONDS >= self.JOB_LEASE_SECONDS:
            msg = "JOB_HEARTBEAT_SECONDS must be strictly less than JOB_LEASE_SECONDS."
            raise ValueError(msg)
        if self.ARGON2_MEMORY_COST_KIB < 8 * self.ARGON2_PARALLELISM:
            msg = "ARGON2_MEMORY_COST_KIB must be at least 8 * ARGON2_PARALLELISM."
            raise ValueError(msg)

    def _validate_production_flags(self) -> None:
        if self.APP_ENV != "production":
            return
        if self.AUTH_TRANSPORT == "cookie" and not self.COOKIE_SECURE:
            msg = (
                "COOKIE_SECURE must be true when APP_ENV='production' and AUTH_TRANSPORT='cookie'."
            )
            raise ValueError(msg)
        if self.DB_SSL_MODE == "disable":
            warnings.warn(
                "DB_SSL_MODE=disable is insecure when APP_ENV='production'; "
                "use DB_SSL_MODE=require.",
                UserWarning,
                stacklevel=2,
            )


def load_settings() -> Settings:
    """Instantiate fail-fast Settings strictly from current OS environment variables."""
    return Settings()  # type: ignore[call-arg]


def resolve_backend_path(path: str | Path) -> Path:
    """Resolve a relative catalog path against cwd first, then backend/ root."""
    candidate = Path(path)
    if candidate.is_absolute() or candidate.exists():
        return candidate
    backend_root = Path(__file__).resolve().parents[3]
    fallback = backend_root / candidate
    if fallback.exists():
        return fallback
    return candidate


def check_banned_model_slug(provider_id: str, model_id: str) -> str | None:
    """Return an error message if provider/model matches a banned legacy or retired slug."""
    for pattern in _GLOBAL_BANNED_SLUG_PATTERNS:
        if pattern.search(model_id):
            return f"Banned legacy model slug detected: {provider_id}/{model_id}"
    if provider_id == "groq":
        for pattern in _GROQ_RETIRED_LLAMA_PATTERNS:
            if pattern.search(model_id):
                return f"Banned retired Groq Llama slug detected: {provider_id}/{model_id}"
    return None


def _check_banned_slug(provider_id: str, model_id: str) -> str | None:
    return check_banned_model_slug(provider_id, model_id)


def _check_verified_at_rules(
    label: str,
    verification_status: Any,
    verified_at: Any,
) -> str | None:
    if verification_status != "candidate_unverified":
        if not isinstance(verified_at, str) or not verified_at:
            return f"{label}: verified_at ISO date is required when status is {verification_status}"
        try:
            date.fromisoformat(verified_at)
        except ValueError:
            return f"{label}: verified_at '{verified_at}' is not a valid ISO-8601 date"
    elif verified_at is not None:
        if not isinstance(verified_at, str):
            return f"{label}: verified_at must be an ISO-8601 date string or null"
        try:
            date.fromisoformat(verified_at)
        except ValueError:
            return f"{label}: verified_at '{verified_at}' is not a valid ISO-8601 date"
    return None


def _validate_schemas(provider_raw: dict[str, Any], pricing_raw: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    for err in sorted(
        Draft202012Validator(PROVIDER_CATALOG_SCHEMA).iter_errors(provider_raw),
        key=lambda e: list(e.path),
    ):
        loc = ".".join(str(part) for part in err.path) or "<root>"
        errors.append(f"provider_catalog schema error at {loc}: {err.message}")
    for err in sorted(
        Draft202012Validator(PRICING_CATALOG_SCHEMA).iter_errors(pricing_raw),
        key=lambda e: list(e.path),
    ):
        loc = ".".join(str(part) for part in err.path) or "<root>"
        errors.append(f"pricing_catalog schema error at {loc}: {err.message}")
    return errors


def _validate_models_and_pricing(
    provider_raw: dict[str, Any],
    pricing_raw: dict[str, Any],
    provider_ids: set[str],
) -> tuple[list[str], set[tuple[str, str]]]:
    errors: list[str] = []
    model_keys: set[tuple[str, str]] = set()
    model_rates = pricing_raw.get("model_rates", {})

    for model in provider_raw.get("models", []):
        provider_id = model["provider_id"]
        model_id = model["model_id"]
        key = (provider_id, model_id)
        if key in model_keys:
            errors.append(f"Duplicate model entry: {provider_id}/{model_id}")
        model_keys.add(key)

        if provider_id not in provider_ids:
            errors.append(f"Model references unknown provider_id '{provider_id}': {model_id}")

        banned_err = _check_banned_slug(provider_id, model_id)
        if banned_err is not None:
            errors.append(banned_err)

        date_err = _check_verified_at_rules(
            f"model {provider_id}/{model_id}",
            model["verification_status"],
            model["verified_at"],
        )
        if date_err is not None:
            errors.append(date_err)

        rate_key = f"{provider_id}/{model_id}"
        if rate_key not in model_rates:
            errors.append(f"Missing pricing_catalog.model_rates entry for '{rate_key}'")

    return errors, model_keys


def _validate_single_embedding_dims(
    profile: dict[str, Any],
    supported_dims: set[int],
) -> list[str]:
    errors: list[str] = []
    space_key = profile["space_key"]
    native_dims = profile["native_dims"]
    indexed_dims = profile["indexed_dims"]
    mrl_truncate_to = profile["mrl_truncate_to"]

    if indexed_dims > MAX_HALFVEC_HNSW_DIMS:
        errors.append(
            f"embedding_profile '{space_key}' indexed_dims={indexed_dims} "
            f"exceeds {MAX_HALFVEC_HNSW_DIMS} halfvec HNSW cap."
        )
    if indexed_dims not in supported_dims:
        errors.append(
            f"embedding_profile '{space_key}' indexed_dims={indexed_dims} is not in "
            f"SUPPORTED_INDEXED_EMBEDDING_DIMS ({sorted(supported_dims)})."
        )
    needs_truncation = native_dims != indexed_dims or native_dims > MAX_HALFVEC_HNSW_DIMS
    if needs_truncation and mrl_truncate_to != indexed_dims:
        errors.append(
            f"embedding_profile '{space_key}' (native_dims={native_dims}, "
            f"indexed_dims={indexed_dims}) requires explicit mrl_truncate_to={indexed_dims}."
        )
    if mrl_truncate_to is not None and mrl_truncate_to > native_dims:
        errors.append(
            f"embedding_profile '{space_key}' mrl_truncate_to={mrl_truncate_to} "
            f"exceeds native_dims={native_dims}."
        )
    return errors


def _validate_embedding_profiles(
    provider_raw: dict[str, Any],
    provider_ids: set[str],
    model_keys: set[tuple[str, str]],
    supported_dims: set[int],
) -> list[str]:
    errors: list[str] = []
    seen_spaces: set[str] = set()

    for profile in provider_raw.get("embedding_profiles", []):
        space_key = profile["space_key"]
        provider_id = profile["provider_id"]
        model_id = profile["model_id"]

        if space_key in seen_spaces:
            errors.append(f"Duplicate embedding_profiles space_key: '{space_key}'")
        seen_spaces.add(space_key)

        if provider_id not in provider_ids or (provider_id, model_id) not in model_keys:
            errors.append(
                f"embedding_profile '{space_key}' references unknown model "
                f"'{provider_id}/{model_id}'"
            )

        banned_err = _check_banned_slug(provider_id, model_id)
        if banned_err is not None:
            errors.append(banned_err)

        date_err = _check_verified_at_rules(
            f"embedding_profile {space_key}",
            profile["verification_status"],
            profile["verified_at"],
        )
        if date_err is not None:
            errors.append(date_err)

        if profile["enabled"]:
            errors.extend(_validate_single_embedding_dims(profile, supported_dims))

    return errors


def _validate_routing_and_fallbacks(
    provider_raw: dict[str, Any],
    model_keys: set[tuple[str, str]],
) -> list[str]:
    errors: list[str] = []
    for role, ref in provider_raw.get("default_routing", {}).items():
        if ref is None:
            continue
        if (ref["provider_id"], ref["model_id"]) not in model_keys:
            errors.append(
                f"default_routing.{role} references unknown model "
                f"'{ref['provider_id']}/{ref['model_id']}'"
            )
    for group, refs in provider_raw.get("default_fallbacks", {}).items():
        errors.extend(
            f"default_fallbacks.{group} references unknown model "
            f"'{ref['provider_id']}/{ref['model_id']}'"
            for ref in refs
            if (ref["provider_id"], ref["model_id"]) not in model_keys
        )
    return errors


def validate_catalog_offline(
    provider_raw: dict[str, Any],
    pricing_raw: dict[str, Any],
    supported_indexed_embedding_dims: Sequence[int] = DEFAULT_INDEXED_EMBEDDING_DIMS,
) -> list[str]:
    """Run all offline catalog gate checks and return deterministic error strings."""
    errors = _validate_schemas(provider_raw, pricing_raw)
    if errors:
        return errors

    supported_dims = set(supported_indexed_embedding_dims)
    if not supported_dims or any(d <= 0 or d > MAX_HALFVEC_HNSW_DIMS for d in supported_dims):
        return [
            (
                "supported_indexed_embedding_dims must be non-empty positive ints "
                f"<= {MAX_HALFVEC_HNSW_DIMS}."
            )
        ]

    provider_ids: set[str] = set()
    for provider in provider_raw.get("providers", []):
        pid = provider["id"]
        if pid in provider_ids:
            errors.append(f"Duplicate provider id: '{pid}'")
        provider_ids.add(pid)

    model_errors, model_keys = _validate_models_and_pricing(provider_raw, pricing_raw, provider_ids)
    errors.extend(model_errors)
    errors.extend(
        _validate_embedding_profiles(provider_raw, provider_ids, model_keys, supported_dims)
    )
    errors.extend(_validate_routing_and_fallbacks(provider_raw, model_keys))
    return errors


def load_pricing_catalog(path: str | Path) -> PricingCatalog:
    """Load and schema-validate pricing_catalog.json from disk."""
    resolved = resolve_backend_path(path)
    raw = json.loads(resolved.read_text(encoding="utf-8"))
    schema_errors = [
        f"pricing_catalog schema error at {'.'.join(str(p) for p in err.path) or '<root>'}: "
        f"{err.message}"
        for err in Draft202012Validator(PRICING_CATALOG_SCHEMA).iter_errors(raw)
    ]
    if schema_errors:
        raise ValueError("; ".join(schema_errors))
    return PricingCatalog.model_validate(raw)


def load_provider_catalog(
    path: str | Path,
    *,
    pricing_path: str | Path,
    supported_indexed_embedding_dims: Sequence[int] = DEFAULT_INDEXED_EMBEDDING_DIMS,
) -> ProviderCatalog:
    """Load provider and pricing catalogs, failing loudly on any offline gate violation."""
    resolved_provider = resolve_backend_path(path)
    resolved_pricing = resolve_backend_path(pricing_path)
    provider_raw = json.loads(resolved_provider.read_text(encoding="utf-8"))
    pricing_raw = json.loads(resolved_pricing.read_text(encoding="utf-8"))
    errors = validate_catalog_offline(
        provider_raw,
        pricing_raw,
        supported_indexed_embedding_dims,
    )
    if errors:
        raise ValueError("Catalog offline gate failed: " + "; ".join(errors))
    return ProviderCatalog.model_validate(provider_raw)
