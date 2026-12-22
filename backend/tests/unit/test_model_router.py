from __future__ import annotations

import ast
import base64
import json
import math
import secrets
from decimal import Decimal
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from provena.core.config import Settings
from provena.core.security import ByokKeyring
from provena.providers import router as router_mod
from provena.providers.adapters.base import (
    FAILOVER_REASON_CODES,
    ChatMessage,
    ChatRequest,
    ImagePart,
)
from provena.providers.catalog import load_catalog_service
from provena.providers.router import (
    ModelRouter,
    compute_cooldown_seconds,
    compute_estimated_cost_usd,
    estimate_chat_tokens_async,
    estimate_text_tokens_sync,
)


def _make_settings() -> Settings:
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
    )


@pytest.mark.unit
def test_failover_reason_codes_match_sse_schema_verbatim() -> None:
    schema_path = Path(__file__).resolve().parents[3] / "contracts" / "sse-events.schema.json"
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    expected = set(schema["$defs"]["failover_reason_code"]["enum"])
    assert set(FAILOVER_REASON_CODES) == expected
    assert len(FAILOVER_REASON_CODES) == len(expected)


@pytest.mark.unit
def test_router_constructor_rejects_dangerous_defaults() -> None:
    settings = _make_settings()
    catalog = load_catalog_service(settings)
    keyring = ByokKeyring.from_settings(settings)
    factory = AsyncMock()

    with pytest.raises(ValueError, match="base_cooldown_seconds"):
        ModelRouter(
            session_factory=factory,
            settings=settings,
            catalog=catalog,
            keyring=keyring,
            base_cooldown_seconds=0.0,
        )

    with pytest.raises(ValueError, match="max_cooldown_seconds"):
        ModelRouter(
            session_factory=factory,
            settings=settings,
            catalog=catalog,
            keyring=keyring,
            base_cooldown_seconds=30.0,
            max_cooldown_seconds=10.0,
        )

    with pytest.raises(ValueError, match="jitter_ratio"):
        ModelRouter(
            session_factory=factory,
            settings=settings,
            catalog=catalog,
            keyring=keyring,
            jitter_ratio=0.9,
        )


@pytest.mark.unit
def test_exponential_backoff_and_retry_after_clamping() -> None:
    c1 = compute_cooldown_seconds(1, base_cooldown_seconds=15.0, max_cooldown_seconds=300.0)
    c2 = compute_cooldown_seconds(2, base_cooldown_seconds=15.0, max_cooldown_seconds=300.0)
    c3 = compute_cooldown_seconds(3, base_cooldown_seconds=15.0, max_cooldown_seconds=300.0)
    c_cap = compute_cooldown_seconds(10, base_cooldown_seconds=15.0, max_cooldown_seconds=300.0)
    assert (c1, c2, c3, c_cap) == (15.0, 30.0, 60.0, 300.0)

    # Honors Retry-After when higher than backoff, clamped by max_cooldown_seconds
    assert (
        compute_cooldown_seconds(
            1, base_cooldown_seconds=15.0, max_cooldown_seconds=300.0, retry_after_seconds=90
        )
        == 90.0
    )
    assert (
        compute_cooldown_seconds(
            1, base_cooldown_seconds=15.0, max_cooldown_seconds=300.0, retry_after_seconds=9999
        )
        == 300.0
    )


@pytest.mark.unit
def test_cost_calculation_free_tier_and_unknown_custom_endpoint() -> None:
    catalog = load_catalog_service(_make_settings())
    some_model = catalog.provider_catalog.models[0]

    assert compute_estimated_cost_usd(
        catalog,
        some_model.provider_id,
        some_model.model_id,
        is_system_free_tier=True,
        input_tokens=5000,
        output_tokens=1000,
    ) == Decimal("0.000000")

    assert (
        compute_estimated_cost_usd(
            catalog,
            "custom_openai",
            "my-local-model",
            is_system_free_tier=False,
            input_tokens=5000,
            output_tokens=1000,
        )
        is None
    )


@pytest.mark.unit
async def test_token_estimation_uses_thread_and_offline_fallback() -> None:
    req = ChatRequest(
        messages=(
            ChatMessage(
                role="user",
                content="Explain BRPD-14 and বাংলাদেশ ব্যাংক circular amendments." * 5,
                images=(ImagePart(data=b"png", mime_type="image/png"),),
            ),
        ),
        max_output_tokens=500,
    )
    tokens = await estimate_chat_tokens_async(req, image_token_estimate=2048)
    assert tokens > 2048

    # Offline tiktoken fallback must never hang or crash
    text = "abcdefghij"  # 10 chars -> ceil(10 / 3) = 4
    with (
        patch.object(router_mod, "_tiktoken_encoding", None),
        patch.object(router_mod, "_tiktoken_failed", new=False),
        patch("provena.providers.router.tiktoken.get_encoding", side_effect=OSError("offline")),
    ):
        assert estimate_text_tokens_sync(text) == math.ceil(len(text) / 3)
        assert estimate_text_tokens_sync("") == 0


@pytest.mark.unit
def test_zero_hardcoded_model_ids_or_base_urls_in_providers_src() -> None:
    catalog = load_catalog_service(_make_settings())
    forbidden_models = {m.model_id for m in catalog.provider_catalog.models}
    forbidden_urls = {p.base_url for p in catalog.provider_catalog.providers if p.base_url}
    forbidden = forbidden_models | forbidden_urls

    providers_dir = Path(__file__).resolve().parents[2] / "src" / "provena" / "providers"
    hits: list[tuple[str, str]] = []
    for py_file in sorted(providers_dir.rglob("*.py")):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                rel = str(py_file.relative_to(providers_dir))
                hits.extend((rel, needle) for needle in forbidden if needle in node.value)
    assert hits == []
