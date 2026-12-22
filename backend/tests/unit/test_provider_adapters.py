from __future__ import annotations

import asyncio
import base64
import io
import json
import math
import secrets
from contextlib import aclosing
from pathlib import Path
from typing import TYPE_CHECKING, Any

import httpx
import pytest
import respx
from jsonschema import Draft202012Validator

from provena.core.config import EmbeddingProfileConfig, ModelConfig, Settings
from provena.core.errors import SSRFBlockedError
from provena.core.logging import clear_registered_secrets, configure_logging
from provena.providers.adapters import build_default_adapter_registry
from provena.providers.adapters.anthropic import AnthropicAdapter
from provena.providers.adapters.base import (
    AdapterCallContext,
    AdapterCapabilities,
    ChatAdapter,
    ChatMessage,
    ChatRequest,
    EmbeddingAdapter,
    EmbeddingRequest,
    FailoverEvent,
    ImagePart,
    ProviderCallError,
    RerankAdapter,
    RerankRequest,
    ToolCall,
    ToolDefinition,
    batch_items,
    parse_retry_after,
    truncate_and_normalize_vector,
)
from provena.providers.adapters.cloudflare_embed import CloudflareEmbedAdapter
from provena.providers.adapters.gemini import GeminiAdapter
from provena.providers.adapters.jina_cohere import CohereRerankAdapter, JinaAdapter
from provena.providers.adapters.openai_compat import OpenAICompatAdapter
from provena.providers.catalog import CatalogService, load_catalog_service

if TYPE_CHECKING:
    from collections.abc import AsyncIterator


def _make_settings(
    *,
    openrouter_deny: bool = False,
    allow_http: bool = False,
    allow_private: bool = False,
) -> Settings:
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
        OPENROUTER_DATA_COLLECTION_DENY=openrouter_deny,
        ALLOW_HTTP_CUSTOM_ENDPOINTS=allow_http,
        ALLOW_PRIVATE_CUSTOM_ENDPOINTS=allow_private,
    )


def _ctx(  # noqa: PLR0913 — explicit test context overrides
    catalog: CatalogService,
    provider_id: str,
    model_id: str,
    *,
    base_url_override: str | None = None,
    data_collection_deny: bool = False,
    account_id: str | None = None,
    capabilities_override: AdapterCapabilities | None = None,
) -> AdapterCallContext:
    provider = catalog.require_provider(provider_id)
    model = catalog.get_model(provider_id, model_id)
    caps = (
        capabilities_override
        if capabilities_override is not None
        else (
            AdapterCapabilities.from_model_config(model)
            if model is not None
            else AdapterCapabilities.fallback_for_provider(provider)
        )
    )
    resolved_base = (
        base_url_override if base_url_override is not None else (provider.base_url or "")
    )
    return AdapterCallContext(
        provider=provider,
        model_id=model_id,
        capabilities=caps,
        base_url=resolved_base,
        data_collection_deny=data_collection_deny,
        account_id=account_id,
    )


def _sse_bytes(lines: list[str]) -> bytes:
    return ("\n".join(lines) + "\n\n").encode("utf-8")


@pytest.mark.unit
def test_default_adapter_registry_satisfies_protocols_and_catalog_kinds() -> None:
    settings = _make_settings()
    catalog = load_catalog_service(settings)
    registry = build_default_adapter_registry(settings)

    for provider in catalog.provider_catalog.providers:
        assert provider.adapter_kind in registry

    assert isinstance(registry["gemini"], ChatAdapter)
    assert isinstance(registry["gemini"], EmbeddingAdapter)
    assert isinstance(registry["openai_compat"], ChatAdapter)
    assert isinstance(registry["openai_compat"], EmbeddingAdapter)
    assert isinstance(registry["anthropic"], ChatAdapter)
    assert isinstance(registry["cloudflare_embed"], EmbeddingAdapter)
    assert isinstance(registry["jina"], EmbeddingAdapter)
    assert isinstance(registry["jina"], RerankAdapter)
    assert isinstance(registry["cohere"], RerankAdapter)


@pytest.mark.unit
def test_failover_event_matches_sse_json_schema() -> None:
    schema_path = Path(__file__).resolve().parents[3] / "contracts" / "sse-events.schema.json"
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    validator = Draft202012Validator(schema)

    event = FailoverEvent(
        from_provider="gemini",
        to_provider="openrouter",
        reason_code="rate_limited",
        message="Switched provider after rate limit (Bearer sk-or-v1-secret1234567890).",
        from_model="m1",
        to_model="m2",
    )
    payload = event.to_sse_payload()
    assert set(payload.keys()) == {"from_provider", "to_provider", "reason_code", "message"}
    assert "sk-or-v1-secret" not in payload["message"]
    validator.validate({"event": "failover_toast", "data": payload})


@pytest.mark.unit
def test_truncate_and_normalize_vector_rules_and_strict_dim_check() -> None:
    # 1. l2_manual + truncated (< native_dims) -> unit L2 norm
    raw = [3.0, 4.0, 99.0, 100.0]
    normed = truncate_and_normalize_vector(
        raw,
        native_dims=4,
        target_dims=2,
        mrl_truncate_to=2,
        normalization_mode="l2_manual",
        provider_id="p",
        model_id="m",
    )
    assert len(normed) == 2
    assert math.isclose(math.sqrt(sum(v * v for v in normed)), 1.0, rel_tol=1e-9, abs_tol=1e-9)
    assert math.isclose(normed[0], 0.6, rel_tol=1e-9)
    assert math.isclose(normed[1], 0.8, rel_tol=1e-9)

    # 2. native auto-normalized -> skips manual L2 norm even when truncated
    unchanged = truncate_and_normalize_vector(
        [3.0, 4.0, 99.0, 100.0],
        native_dims=4,
        target_dims=2,
        mrl_truncate_to=2,
        normalization_mode="native",
    )
    assert unchanged == [3.0, 4.0]

    # 3. l2_manual + NOT truncated (== native_dims) -> skips manual L2 norm
    full_dim = truncate_and_normalize_vector(
        [3.0, 4.0],
        native_dims=2,
        target_dims=2,
        mrl_truncate_to=None,
        normalization_mode="l2_manual",
    )
    assert full_dim == [3.0, 4.0]

    # 4. Strict output dimension check rejects shorter/mismatched vectors
    with pytest.raises(ProviderCallError) as short_exc:
        truncate_and_normalize_vector(
            [1.0, 2.0],
            native_dims=4,
            target_dims=3,
            mrl_truncate_to=3,
            normalization_mode="l2_manual",
        )
    assert short_exc.value.reason_code == "invalid_response"

    with pytest.raises(ProviderCallError) as mismatch_exc:
        truncate_and_normalize_vector(
            [1.0, 2.0, 3.0],
            native_dims=2,
            target_dims=2,
            mrl_truncate_to=None,
            normalization_mode="native",
        )
    assert mismatch_exc.value.reason_code == "invalid_response"

    # 5. Zero-norm and non-finite rejected
    with pytest.raises(ProviderCallError) as zero_exc:
        truncate_and_normalize_vector(
            [0.0, 0.0, 1.0],
            native_dims=3,
            target_dims=2,
            mrl_truncate_to=2,
            normalization_mode="l2_manual",
        )
    assert zero_exc.value.reason_code == "invalid_response"

    with pytest.raises(ProviderCallError) as nan_exc:
        truncate_and_normalize_vector(
            [float("nan"), 1.0],
            native_dims=2,
            target_dims=2,
            mrl_truncate_to=None,
            normalization_mode="native",
        )
    assert nan_exc.value.reason_code == "invalid_response"


@pytest.mark.unit
def test_batch_items_and_retry_after_bounds() -> None:
    assert [len(b) for b in batch_items(list(range(50)), 64)] == [32, 18]
    with pytest.raises(ValueError, match="batch_size"):
        batch_items(["a"], 0)

    assert parse_retry_after(httpx.Headers({"retry-after": "12"})) == 12
    assert parse_retry_after(httpx.Headers({"retry-after": "999999"})) == 3600
    assert parse_retry_after(httpx.Headers({"retry-after": "not-a-number"})) is None


@pytest.mark.unit
async def test_gemini_chat_thinking_modes_thought_signature_vision_and_structured_json() -> None:
    clear_registered_secrets()
    log_buf = io.StringIO()
    configure_logging(stream=log_buf)

    settings = _make_settings()
    catalog = load_catalog_service(settings)
    gemini_models = [
        m
        for m in catalog.provider_catalog.models
        if m.provider_id == "gemini" and m.model_kind == "chat"
    ]
    model = next(m for m in gemini_models if m.supports_vision and m.supports_thought_signature)
    adapter = GeminiAdapter(settings)
    captured_payloads: list[dict[str, Any]] = []
    captured_urls: list[str] = []
    captured_headers: list[httpx.Headers] = []
    fake_key = "fake-gemini-secret-xyz987654"

    router = respx.MockRouter(assert_all_called=True)

    def handler(request: httpx.Request) -> httpx.Response:
        captured_urls.append(str(request.url))
        captured_headers.append(request.headers)
        captured_payloads.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {"text": '{"ok": true}', "thoughtSignature": "sig-out-123"},
                                {
                                    "functionCall": {"name": "lookup", "args": {"code": "BRPD-14"}},
                                    "thoughtSignature": "sig-tool-456",
                                },
                            ]
                        },
                        "finishReason": "STOP",
                    }
                ],
                "usageMetadata": {
                    "promptTokenCount": 42,
                    "candidatesTokenCount": 18,
                    "thoughtsTokenCount": 7,
                },
            },
        )

    router.post(
        f"{catalog.require_provider('gemini').base_url}/models/{model.model_id}:generateContent"
    ).mock(side_effect=handler)

    req = ChatRequest(
        messages=(
            ChatMessage(role="system", content="Ground strictly in evidence."),
            ChatMessage(
                role="assistant",
                content="Previous thought",
                thought_signature="sig-in-999",
                tool_calls=(
                    ToolCall(
                        id="c1",
                        name="lookup",
                        arguments={"code": "BRPD-14"},
                        thought_signature="sig-tc-in",
                    ),
                ),
            ),
            ChatMessage(
                role="user",
                content="Read this table",
                images=(ImagePart(data=b"\x89PNG\r\n\x1a\n", mime_type="image/png"),),
            ),
        ),
        thinking_level="low",
        response_format_json_schema={"type": "object", "properties": {"ok": {"type": "boolean"}}},
        tools=(
            ToolDefinition(
                name="lookup",
                description="Lookup circular",
                parameters_schema={"type": "object"},
            ),
        ),
    )

    resp = await adapter.chat(
        _ctx(catalog, "gemini", model.model_id),
        req,
        api_key=fake_key,
        http_transport=httpx.MockTransport(router.async_handler),
    )

    assert "key=" not in captured_urls[0]
    assert captured_headers[0]["x-goog-api-key"] == fake_key
    body = captured_payloads[0]
    assert body["systemInstruction"]["parts"][0]["text"] == "Ground strictly in evidence."
    assert body["generationConfig"]["thinkingConfig"] == {"thinkingLevel": "low"}
    assert body["generationConfig"]["responseMimeType"] == "application/json"
    assert "responseJsonSchema" in body["generationConfig"]
    assert body["contents"][0]["parts"][0]["thoughtSignature"] == "sig-in-999"
    assert body["contents"][0]["parts"][1]["thoughtSignature"] == "sig-tc-in"
    assert body["contents"][1]["parts"][1]["inlineData"]["mimeType"] == "image/png"

    assert resp.thought_signature == "sig-out-123"
    assert resp.tool_calls[0].thought_signature == "sig-tool-456"
    assert resp.parsed_json == {"ok": True}
    assert resp.usage.input_tokens == 42
    assert resp.usage.output_tokens == 25  # 18 candidates + 7 thoughts

    # Verify thinking_budget and none modes driven purely by catalog capabilities
    budget_caps = AdapterCapabilities.from_model_config(
        model.model_copy(
            update={"thinking_param_mode": "thinking_budget", "supports_thought_signature": False}
        )
    )
    none_caps = AdapterCapabilities.from_model_config(
        model.model_copy(
            update={"thinking_param_mode": "none", "supports_thought_signature": False}
        )
    )
    router2 = respx.MockRouter(assert_all_called=True)
    router2.post(
        f"{catalog.require_provider('gemini').base_url}/models/{model.model_id}:generateContent"
    ).mock(side_effect=handler)
    budget_req = ChatRequest(
        messages=(ChatMessage(role="user", content="hi"),),
        thinking_budget_tokens=256,
    )
    await adapter.chat(
        _ctx(catalog, "gemini", model.model_id, capabilities_override=budget_caps),
        budget_req,
        api_key=fake_key,
        http_transport=httpx.MockTransport(router2.async_handler),
    )
    assert captured_payloads[-1]["generationConfig"]["thinkingConfig"] == {"thinkingBudget": 256}

    router3 = respx.MockRouter(assert_all_called=True)
    router3.post(
        f"{catalog.require_provider('gemini').base_url}/models/{model.model_id}:generateContent"
    ).mock(side_effect=handler)
    await adapter.chat(
        _ctx(catalog, "gemini", model.model_id, capabilities_override=none_caps),
        req,
        api_key=fake_key,
        http_transport=httpx.MockTransport(router3.async_handler),
    )
    assert "thinkingConfig" not in captured_payloads[-1]["generationConfig"]
    assert "thoughtSignature" not in json.dumps(captured_payloads[-1]["contents"])
    assert fake_key not in log_buf.getvalue()


@pytest.mark.unit
async def test_gemini_embeddings_mrl_manual_l2_norm_vs_native() -> None:
    settings = _make_settings()
    catalog = load_catalog_service(settings)
    adapter = GeminiAdapter(settings)
    base = catalog.require_provider("gemini").base_url

    l2_profile = next(
        ep
        for ep in catalog.provider_catalog.embedding_profiles
        if ep.provider_id == "gemini" and ep.normalization_mode == "l2_manual"
    )
    native_profile = next(
        ep
        for ep in catalog.provider_catalog.embedding_profiles
        if ep.provider_id == "gemini" and ep.normalization_mode == "native"
    )

    # Return unnormalized vector of length indexed_dims (< native_dims)
    unnormalized = [float((i % 7) + 1) for i in range(l2_profile.indexed_dims)]
    router = respx.MockRouter(assert_all_called=True)
    captured: list[dict[str, Any]] = []

    def batch_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        captured.append(body)
        return httpx.Response(
            200,
            json={"embeddings": [{"values": list(unnormalized)} for _ in body["requests"]]},
        )

    router.post(f"{base}/models/{l2_profile.model_id}:batchEmbedContents").mock(
        side_effect=batch_handler
    )
    res_l2 = await adapter.embed(
        _ctx(catalog, "gemini", l2_profile.model_id),
        EmbeddingRequest(texts=("doc one", "doc two"), profile=l2_profile, input_type="document"),
        api_key="fake-gemini-embed-key",
        http_transport=httpx.MockTransport(router.async_handler),
    )
    assert captured[0]["requests"][0]["outputDimensionality"] == l2_profile.mrl_truncate_to
    assert captured[0]["requests"][0]["taskType"] == "RETRIEVAL_DOCUMENT"
    assert res_l2.dimensions == l2_profile.indexed_dims
    for vec in res_l2.vectors:
        assert len(vec) == l2_profile.indexed_dims
        norm = math.sqrt(sum(v * v for v in vec))
        assert math.isclose(norm, 1.0, rel_tol=1e-6, abs_tol=1e-6)

    # Auto-normalized profile must NOT alter vector magnitude
    raw_native = [2.0] * native_profile.indexed_dims
    router_nat = respx.MockRouter(assert_all_called=True)
    router_nat.post(f"{base}/models/{native_profile.model_id}:embedContent").mock(
        return_value=httpx.Response(200, json={"embedding": {"values": raw_native}})
    )
    res_nat = await adapter.embed(
        _ctx(catalog, "gemini", native_profile.model_id),
        EmbeddingRequest(texts=("query text",), profile=native_profile, input_type="query"),
        api_key="fake-gemini-embed-key",
        http_transport=httpx.MockTransport(router_nat.async_handler),
    )
    assert res_nat.vectors[0] == raw_native


@pytest.mark.unit
async def test_openrouter_data_collection_deny_toggle() -> None:
    catalog_default = load_catalog_service(_make_settings(openrouter_deny=False))
    or_base = catalog_default.require_provider("openrouter").base_url
    or_model = next(
        m
        for m in catalog_default.provider_catalog.models
        if m.provider_id == "openrouter" and m.model_kind == "chat"
    )
    groq_base = catalog_default.require_provider("groq").base_url
    groq_model = next(
        m
        for m in catalog_default.provider_catalog.models
        if m.provider_id == "groq" and m.model_kind == "chat"
    )

    payloads: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        payloads.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "hello"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5},
            },
        )

    # 1. Disabled by both env & credential -> omitted
    adapter_off = OpenAICompatAdapter(_make_settings(openrouter_deny=False))
    r1 = respx.MockRouter(assert_all_called=True)
    r1.post(f"{or_base}/chat/completions").mock(side_effect=handler)
    await adapter_off.chat(
        _ctx(catalog_default, "openrouter", or_model.model_id, data_collection_deny=False),
        ChatRequest(messages=(ChatMessage(role="user", content="hi"),)),
        api_key="fake-or-key",
        http_transport=httpx.MockTransport(r1.async_handler),
    )
    assert "provider" not in payloads[-1]

    # 2. Enabled on credential -> injected
    r2 = respx.MockRouter(assert_all_called=True)
    r2.post(f"{or_base}/chat/completions").mock(side_effect=handler)
    await adapter_off.chat(
        _ctx(catalog_default, "openrouter", or_model.model_id, data_collection_deny=True),
        ChatRequest(messages=(ChatMessage(role="user", content="hi"),)),
        api_key="fake-or-key",
        http_transport=httpx.MockTransport(r2.async_handler),
    )
    assert payloads[-1]["provider"] == {"data_collection": "deny"}

    # 3. Enabled by env flag -> injected even when credential flag False
    adapter_env = OpenAICompatAdapter(_make_settings(openrouter_deny=True))
    r3 = respx.MockRouter(assert_all_called=True)
    r3.post(f"{or_base}/chat/completions").mock(side_effect=handler)
    await adapter_env.chat(
        _ctx(catalog_default, "openrouter", or_model.model_id, data_collection_deny=False),
        ChatRequest(messages=(ChatMessage(role="user", content="hi"),)),
        api_key="fake-or-key",
        http_transport=httpx.MockTransport(r3.async_handler),
    )
    assert payloads[-1]["provider"] == {"data_collection": "deny"}

    # 4. Non-OpenRouter provider (Groq) never receives OpenRouter-only provider key
    r4 = respx.MockRouter(assert_all_called=True)
    r4.post(f"{groq_base}/chat/completions").mock(side_effect=handler)
    await adapter_env.chat(
        _ctx(catalog_default, "groq", groq_model.model_id, data_collection_deny=True),
        ChatRequest(messages=(ChatMessage(role="user", content="hi"),)),
        api_key="fake-groq-key",
        http_transport=httpx.MockTransport(r4.async_handler),
    )
    assert "provider" not in payloads[-1]


@pytest.mark.unit
async def test_openai_compat_embeddings_sort_and_mrl_norm() -> None:
    settings = _make_settings()
    catalog = load_catalog_service(settings)
    adapter = OpenAICompatAdapter(settings)
    or_base = catalog.require_provider("openrouter").base_url
    profile = next(
        ep
        for ep in catalog.provider_catalog.embedding_profiles
        if ep.provider_id == "openrouter" and ep.normalization_mode == "l2_manual"
    )
    v0 = [2.0] * profile.native_dims
    v1 = [5.0] * profile.native_dims

    router = respx.MockRouter(assert_all_called=True)
    router.post(f"{or_base}/embeddings").mock(
        return_value=httpx.Response(
            200,
            json={
                "data": [
                    {"index": 1, "embedding": v1},
                    {"index": 0, "embedding": v0},
                ],
                "usage": {"prompt_tokens": 12},
            },
        )
    )
    res = await adapter.embed(
        _ctx(catalog, "openrouter", profile.model_id),
        EmbeddingRequest(texts=("first", "second"), profile=profile),
        api_key="fake-or-key",
        http_transport=httpx.MockTransport(router.async_handler),
    )
    assert len(res.vectors) == 2
    assert len(res.vectors[0]) == profile.indexed_dims
    assert math.isclose(math.sqrt(sum(x * x for x in res.vectors[0])), 1.0, abs_tol=1e-6)
    assert math.isclose(math.sqrt(sum(x * x for x in res.vectors[1])), 1.0, abs_tol=1e-6)
    assert res.usage.input_tokens == 12


@pytest.mark.unit
async def test_custom_endpoint_ssrf_and_real_dns_rebinding_blocked() -> None:
    settings = _make_settings(allow_http=False, allow_private=False)
    catalog = load_catalog_service(settings)
    adapter = OpenAICompatAdapter(settings)
    req = ChatRequest(messages=(ChatMessage(role="user", content="ping"),))

    # 1. Raw metadata / loopback / mapped IPv6 / localhost blocked before transport
    for blocked in (
        "http://169.254.169.254/v1",
        "https://169.254.169.254/v1",
        "https://127.0.0.1/v1",
        "https://localhost/v1",
        "https://[::ffff:127.0.0.1]/v1",
    ):
        with pytest.raises(SSRFBlockedError):
            await adapter.chat(
                _ctx(catalog, "custom_openai", "custom-model", base_url_override=blocked),
                req,
                api_key="fake-custom-key",
            )

    # 2. Real SSRFGuardedTransport DNS-rebinding check (http_transport=None!)
    async def rebind_resolver(_host: str, _port: int) -> list[str]:
        return ["169.254.169.254"]

    async def mixed_resolver(_host: str, _port: int) -> list[str]:
        return ["93.184.216.34", "127.0.0.1"]

    for evil_resolver in (rebind_resolver, mixed_resolver):
        with pytest.raises(SSRFBlockedError):
            await adapter.chat(
                _ctx(
                    catalog,
                    "custom_openai",
                    "custom-model",
                    base_url_override="https://rebind.example.test/v1",
                ),
                req,
                api_key="fake-custom-key",
                http_transport=None,
                resolver=evil_resolver,
            )


@pytest.mark.unit
async def test_anthropic_vision_structured_output_and_streaming() -> None:
    settings = _make_settings()
    catalog = load_catalog_service(settings)
    adapter = AnthropicAdapter(settings)
    base = catalog.require_provider("anthropic").base_url
    captured: list[dict[str, Any]] = []
    captured_headers: list[httpx.Headers] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured_headers.append(request.headers)
        captured.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(
            200,
            json={
                "content": [
                    {
                        "type": "tool_use",
                        "id": "tu_1",
                        "name": "provena_structured_output",
                        "input": {"verdict": "supported"},
                    }
                ],
                "stop_reason": "tool_use",
                "usage": {"input_tokens": 30, "output_tokens": 11},
            },
        )

    router = respx.MockRouter(assert_all_called=True)
    router.post(f"{base}/messages").mock(side_effect=handler)
    resp = await adapter.chat(
        _ctx(catalog, "anthropic", "custom-claude-slot"),
        ChatRequest(
            messages=(
                ChatMessage(role="system", content="Strict grounding."),
                ChatMessage(
                    role="user",
                    content="Inspect scan",
                    images=(ImagePart(data=b"imgbytes", mime_type="image/jpeg"),),
                ),
            ),
            response_format_json_schema={
                "type": "object",
                "properties": {"verdict": {"type": "string"}},
            },
        ),
        api_key="fake-anthropic-key",
        http_transport=httpx.MockTransport(router.async_handler),
    )
    assert captured_headers[0]["x-api-key"] == "fake-anthropic-key"
    assert captured_headers[0]["anthropic-version"] == "2023-06-01"
    assert captured[0]["system"] == "Strict grounding."
    assert captured[0]["tool_choice"] == {"type": "tool", "name": "provena_structured_output"}
    assert captured[0]["messages"][0]["content"][1]["source"]["type"] == "base64"
    assert resp.parsed_json == {"verdict": "supported"}
    assert resp.usage.input_tokens == 30
    assert resp.usage.output_tokens == 11

    # Streaming SSE
    sse_data = _sse_bytes(
        [
            "event: message_start",
            'data: {"type":"message_start","message":{"usage":{"input_tokens":9}}}',
            "",
            "event: content_block_delta",
            'data: {"type":"content_block_delta","delta":{"type":"text_delta","text":"বাংলা "}}',
            "",
            "event: content_block_delta",
            'data: {"type":"content_block_delta","delta":{"type":"text_delta","text":"bank"}}',
            "",
            "event: message_delta",
            (
                'data: {"type":"message_delta",'
                '"delta":{"stop_reason":"end_turn"},"usage":{"output_tokens":4}}'
            ),
            "",
            "event: message_stop",
            'data: {"type":"message_stop"}',
        ]
    )
    rs = respx.MockRouter(assert_all_called=True)
    rs.post(f"{base}/messages").mock(
        return_value=httpx.Response(
            200, headers={"content-type": "text/event-stream"}, content=sse_data
        )
    )
    chunks = [
        c
        async for c in adapter.stream_chat(
            _ctx(catalog, "anthropic", "custom-claude-slot"),
            ChatRequest(messages=(ChatMessage(role="user", content="stream"),)),
            api_key="fake-anthropic-key",
            http_transport=httpx.MockTransport(rs.async_handler),
        )
    ]
    assert "".join(c.delta_text for c in chunks) == "বাংলা bank"
    assert chunks[-1].is_final is True
    assert chunks[-1].usage is not None
    assert chunks[-1].usage.input_tokens == 9
    assert chunks[-1].usage.output_tokens == 4


@pytest.mark.unit
async def test_cloudflare_embed_bounded_batching_and_retry_backoff() -> None:
    settings = _make_settings()
    catalog = load_catalog_service(settings)
    base = catalog.require_provider("cloudflare_workers_ai").base_url
    base_profile = next(
        ep
        for ep in catalog.provider_catalog.embedding_profiles
        if ep.provider_id == "cloudflare_workers_ai"
    )
    oversized_profile = EmbeddingProfileConfig(**{**base_profile.model_dump(), "batch_size": 64})
    sleeps: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    adapter = CloudflareEmbedAdapter(
        settings,
        max_retries=2,
        base_backoff_seconds=0.1,
        max_retry_delay_seconds=1.0,
        sleep_fn=fake_sleep,
    )
    batch_sizes: list[int] = []
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        body = json.loads(request.content.decode("utf-8"))
        texts = body["text"]
        if attempts == 1:
            return httpx.Response(503, text="transient")
        batch_sizes.append(len(texts))
        return httpx.Response(
            200,
            json={
                "success": True,
                "result": {"data": [[0.1] * base_profile.indexed_dims for _ in texts]},
            },
        )

    router = respx.MockRouter(assert_all_called=True)
    router.post(f"{base}/accounts/acct-123/ai/run/{base_profile.model_id}").mock(
        side_effect=handler
    )
    res = await adapter.embed(
        _ctx(catalog, "cloudflare_workers_ai", base_profile.model_id, account_id="acct-123"),
        EmbeddingRequest(
            texts=tuple(f"chunk {i}" for i in range(50)),
            profile=oversized_profile,
        ),
        api_key="fake-cf-token",
        http_transport=httpx.MockTransport(router.async_handler),
    )
    assert batch_sizes == [32, 18]
    assert len(res.vectors) == 50
    assert sleeps == [0.1]

    # Missing account_id yields clean model_unavailable
    with pytest.raises(ProviderCallError) as exc:
        await adapter.embed(
            _ctx(catalog, "cloudflare_workers_ai", base_profile.model_id, account_id=None),
            EmbeddingRequest(texts=("hello",), profile=base_profile),
            api_key="fake-cf-token",
        )
    assert exc.value.reason_code == "model_unavailable"


@pytest.mark.unit
async def test_jina_and_cohere_adapters_and_graceful_unavailable() -> None:
    settings = _make_settings()
    catalog = load_catalog_service(settings)
    jina = JinaAdapter(settings)
    cohere = CohereRerankAdapter(settings)
    jina_base = catalog.require_provider("jina").base_url
    cohere_base = catalog.require_provider("cohere").base_url

    # Jina rerank sorts descending
    rj = respx.MockRouter(assert_all_called=True)
    rj.post(f"{jina_base}/rerank").mock(
        return_value=httpx.Response(
            200,
            json={
                "results": [
                    {"index": 1, "relevance_score": 0.2},
                    {"index": 0, "relevance_score": 0.9},
                ],
                "usage": {"total_tokens": 25},
            },
        )
    )
    j_res = await jina.rerank(
        _ctx(catalog, "jina", "custom-jina-rerank"),
        RerankRequest(query="interest rate", documents=("a", "b"), top_n=2),
        api_key="fake-jina-key",
        http_transport=httpx.MockTransport(rj.async_handler),
    )
    assert [item.index for item in j_res.results] == [0, 1]
    assert j_res.unavailable is False
    assert j_res.usage.input_tokens == 25

    # Jina embeddings
    j_profile = EmbeddingProfileConfig(
        space_key="jina_test_768",
        provider_id="jina",
        model_id="custom-jina-embed",
        native_dims=768,
        indexed_dims=768,
        mrl_truncate_to=None,
        normalization_mode="native",
        batch_size=16,
        is_active_default=False,
        enabled=True,
        verification_status="account_verified",
        verified_at=None,
    )
    rje = respx.MockRouter(assert_all_called=True)
    rje.post(f"{jina_base}/embeddings").mock(
        return_value=httpx.Response(
            200,
            json={
                "data": [{"index": 0, "embedding": [0.25] * 768}],
                "usage": {"total_tokens": 8},
            },
        )
    )
    je_res = await jina.embed(
        _ctx(catalog, "jina", "custom-jina-embed"),
        EmbeddingRequest(texts=("hello",), profile=j_profile, input_type="query"),
        api_key="fake-jina-key",
        http_transport=httpx.MockTransport(rje.async_handler),
    )
    assert je_res.dimensions == 768
    assert je_res.usage.input_tokens == 8

    # Cohere rerank 404/501 -> clean model_unavailable
    rc = respx.MockRouter(assert_all_called=True)
    rc.post(f"{cohere_base}/rerank").mock(return_value=httpx.Response(404, text="not found"))
    with pytest.raises(ProviderCallError) as exc:
        await cohere.rerank(
            _ctx(catalog, "cohere", "custom-cohere-rerank"),
            RerankRequest(query="q", documents=("d1",)),
            api_key="fake-cohere-key",
            http_transport=httpx.MockTransport(rc.async_handler),
        )
    assert exc.value.reason_code == "model_unavailable"


@pytest.mark.unit
async def test_streaming_cancellation_closes_upstream_httpx_stream() -> None:
    settings = _make_settings()
    catalog = load_catalog_service(settings)
    adapter = OpenAICompatAdapter(settings)
    or_base = catalog.require_provider("openrouter").base_url
    or_model = next(
        m
        for m in catalog.provider_catalog.models
        if m.provider_id == "openrouter" and m.model_kind == "chat"
    )

    closed = False
    first_chunk_emitted = asyncio.Event()

    class _InfiniteSSEStream(httpx.AsyncByteStream):
        async def __aiter__(self) -> AsyncIterator[bytes]:
            first_chunk_emitted.set()
            yield b'data: {"choices":[{"delta":{"content":"first"}}]}\n\n'
            await asyncio.sleep(30)

        async def aclose(self) -> None:
            nonlocal closed
            closed = True

    router = respx.MockRouter(assert_all_called=True)
    router.post(f"{or_base}/chat/completions").mock(
        return_value=httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            stream=_InfiniteSSEStream(),
        )
    )

    async def consume() -> str:
        async with aclosing(
            adapter.stream_chat(
                _ctx(catalog, "openrouter", or_model.model_id),
                ChatRequest(messages=(ChatMessage(role="user", content="stream forever"),)),
                api_key="fake-or-key",
                http_transport=httpx.MockTransport(router.async_handler),
            )
        ) as stream:
            async for chunk in stream:
                return chunk.delta_text
        return ""

    task = asyncio.create_task(consume())
    await asyncio.wait_for(first_chunk_emitted.wait(), timeout=2.0)
    result = await asyncio.wait_for(task, timeout=2.0)
    assert result == "first"
    assert closed is True

    # Also test real asyncio task cancellation while blocked awaiting next SSE chunk
    closed_cancel = False
    got_first_chunk = asyncio.Event()

    class _BlockingStream(httpx.AsyncByteStream):
        async def __aiter__(self) -> AsyncIterator[bytes]:
            yield b'data: {"choices":[{"delta":{"content":"chunk1"}}]}\n\n'
            await asyncio.sleep(30)

        async def aclose(self) -> None:
            nonlocal closed_cancel
            closed_cancel = True

    router_c = respx.MockRouter(assert_all_called=True)
    router_c.post(f"{or_base}/chat/completions").mock(
        return_value=httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            stream=_BlockingStream(),
        )
    )

    async def consume_forever() -> None:
        async with aclosing(
            adapter.stream_chat(
                _ctx(catalog, "openrouter", or_model.model_id),
                ChatRequest(messages=(ChatMessage(role="user", content="cancel me"),)),
                api_key="fake-or-key",
                http_transport=httpx.MockTransport(router_c.async_handler),
            )
        ) as stream:
            async for chunk in stream:
                if chunk.delta_text:
                    got_first_chunk.set()

    cancel_task = asyncio.create_task(consume_forever())
    await asyncio.wait_for(got_first_chunk.wait(), timeout=2.0)
    cancel_task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await cancel_task
    assert closed_cancel is True


@pytest.mark.unit
async def test_adapter_model_capabilities_come_only_from_catalog() -> None:
    settings = _make_settings()
    catalog = load_catalog_service(settings)
    sample_model: ModelConfig = next(
        m
        for m in catalog.provider_catalog.models
        if m.provider_id == "groq" and not m.supports_vision
    )
    caps = AdapterCapabilities.from_model_config(sample_model)
    assert caps.supports_vision is False
    assert caps.tpm_limit == sample_model.tpm_limit
    assert caps.max_request_tokens == sample_model.max_request_tokens
    assert caps.privacy_tier == sample_model.privacy_tier

    adapter = OpenAICompatAdapter(settings)
    with pytest.raises(ProviderCallError) as exc:
        await adapter.chat(
            _ctx(catalog, sample_model.provider_id, sample_model.model_id),
            ChatRequest(
                messages=(
                    ChatMessage(
                        role="user",
                        content="describe image",
                        images=(ImagePart(data=b"abc", mime_type="image/png"),),
                    ),
                )
            ),
            api_key="fake-groq-key",
        )
    assert exc.value.reason_code == "model_unavailable"
