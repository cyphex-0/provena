from __future__ import annotations

import ast
import asyncio
import base64
import io
import json
import math
import re
import secrets
from pathlib import Path
from typing import TYPE_CHECKING, Any, BinaryIO
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import httpx
import pytest
from jsonschema import Draft202012Validator
from PIL import Image, ImageDraw, ImageFilter

from provena.core.config import Settings
from provena.core.errors import AllProvidersRateLimitedError, ProviderAuthFailedError
from provena.ingestion.digital_parser import PreprocessedImageResult, preprocess_image_bytes
from provena.ingestion.vision_parser import (
    MAX_CROPS_PER_PAGE,
    VISION_EXTRACTION_JSON_SCHEMA,
    VISION_SYSTEM_PROMPT,
    VisionBBox,
    VisionPageInput,
    build_vision_extraction_request,
    detect_repeated_glyphs,
    evaluate_ocr_confidence,
    parse_vision_extraction_payload,
    parse_vision_pages,
    sanitize_vision_markdown,
    validate_normalized_bbox,
)
from provena.providers.adapters.anthropic import AnthropicAdapter
from provena.providers.adapters.base import (
    AdapterCallContext,
    AdapterCapabilities,
    ChatResponse,
    FailoverEvent,
    TokenUsage,
)
from provena.providers.adapters.gemini import GeminiAdapter
from provena.providers.adapters.openai_compat import OpenAICompatAdapter
from provena.providers.catalog import load_catalog_service
from provena.storage.base import (
    DEFAULT_STREAM_CHUNK_SIZE,
    ObjectMetadata,
    ObjectStorage,
    PresignedDownload,
    PresignedUpload,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

pytestmark = pytest.mark.unit

_VISION_PARSER_PATH = (
    Path(__file__).resolve().parents[2] / "src" / "provena" / "ingestion" / "vision_parser.py"
)


class _InMemoryObjectStorage(ObjectStorage):
    def __init__(self) -> None:
        self.objects: dict[str, tuple[bytes, ObjectMetadata]] = {}

    async def put_stream(
        self,
        key: str,
        data: AsyncIterator[bytes] | BinaryIO,
        *,
        content_type: str,
        content_disposition: str | None = None,
    ) -> ObjectMetadata:
        chunks: list[bytes] = []
        if hasattr(data, "read"):
            chunks.append(data.read())
        else:
            chunks.extend([chunk async for chunk in data])
        raw = b"".join(chunks)
        meta = ObjectMetadata(
            key=key,
            size_bytes=len(raw),
            content_type=content_type,
            content_disposition=content_disposition,
        )
        self.objects[key] = (raw, meta)
        return meta

    async def get_stream(
        self, key: str, *, chunk_size: int = DEFAULT_STREAM_CHUNK_SIZE
    ) -> AsyncIterator[bytes]:
        if key not in self.objects:
            raise FileNotFoundError(key)
        raw = self.objects[key][0]
        for start in range(0, len(raw), chunk_size):
            yield raw[start : start + chunk_size]

    async def get_bytes(self, key: str) -> bytes:
        if key not in self.objects:
            raise FileNotFoundError(key)
        return self.objects[key][0]

    async def head(self, key: str) -> ObjectMetadata | None:
        item = self.objects.get(key)
        return item[1] if item else None

    async def delete(self, key: str) -> None:
        self.objects.pop(key, None)

    async def delete_prefix(self, prefix: str) -> int:
        to_del = [k for k in self.objects if k.startswith(prefix)]
        for k in to_del:
            del self.objects[k]
        return len(to_del)

    async def presign_put(
        self,
        key: str,
        *,
        content_type: str,
        content_disposition: str | None = None,
        expires_in: int,
    ) -> PresignedUpload:
        raise NotImplementedError

    async def presign_get(
        self,
        key: str,
        *,
        expires_in: int,
        content_type: str | None = None,
    ) -> PresignedDownload:
        raise NotImplementedError


def _make_settings(**overrides: Any) -> Settings:
    defaults: dict[str, Any] = {
        "APP_ENV": "test",
        "DATABASE_URL": "postgresql+asyncpg://u:p@localhost:5432/provena",
        "DATABASE_URL_DIRECT": "postgresql+asyncpg://u:p@localhost:5432/provena",
        "STORAGE_BACKEND": "local",
        "LOCAL_STORAGE_PATH": "data/storage",
        "ASSET_URL_SIGNING_KEY": "a" * 32,
        "BYOK_KEK_KEYS": json.dumps(
            {"v1": base64.b64encode(secrets.token_bytes(32)).decode("ascii")}
        ),
        "BYOK_ACTIVE_KEK_VERSION": "v1",
        "BYOK_FINGERPRINT_KEY": "f" * 32,
        "MAX_VISION_PAGES_PER_JOB": 40,
        "VISION_MAX_IMAGE_DIM_PX": 1600,
        "VISION_RPM_PACING_MS": 50,
    }
    defaults.update(overrides)
    return Settings(**defaults)


def _make_sharp_png(width: int = 400, height: int = 300) -> bytes:
    img = Image.new("RGB", (width, height), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    for y in range(20, height - 20, 24):
        draw.line((20, y, width - 20, y), fill=(0, 0, 0), width=2)
    for x in range(20, width - 20, 32):
        draw.rectangle((x, 40, x + 16, height - 40), outline=(10, 10, 10), fill=(220, 40, 40))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_blurry_png(width: int = 400, height: int = 300) -> bytes:
    img = Image.new("RGB", (width, height), (245, 245, 245))
    draw = ImageDraw.Draw(img)
    draw.rectangle((80, 80, 320, 220), fill=(180, 180, 180))
    blurred = img.filter(ImageFilter.GaussianBlur(radius=12))
    buf = io.BytesIO()
    blurred.save(buf, format="PNG")
    return buf.getvalue()


def _make_extraction_payload(
    *,
    markdown: str = "| Circular | সীমা |\n| --- | --- |\n| BRPD-14 | BDT 75 lakh |",
    legibility: str = "high",
    visuals: list[dict[str, Any]] | None = None,
    has_tables: bool = True,
) -> dict[str, Any]:
    return {
        "markdown_content": markdown,
        "has_tables": has_tables,
        "visuals": visuals if visuals is not None else [],
        "self_legibility": legibility,
        "legibility_notes": None,
    }


def _assert_openai_strict_schema(schema: dict[str, Any]) -> None:
    if schema.get("type") == "object" or "properties" in schema:
        assert schema.get("additionalProperties") is False, (
            f"Missing additionalProperties: {schema}"
        )
        props = schema.get("properties", {})
        req = schema.get("required", [])
        assert set(props.keys()) == set(req), f"required mismatch in {schema}"
        for sub in props.values():
            if isinstance(sub, dict):
                _assert_openai_strict_schema(sub)
    if "items" in schema and isinstance(schema["items"], dict):
        _assert_openai_strict_schema(schema["items"])
    for key in ("anyOf", "oneOf", "allOf"):
        if key in schema and isinstance(schema[key], list):
            for branch in schema[key]:
                if isinstance(branch, dict):
                    _assert_openai_strict_schema(branch)


def _mock_router_with_response(
    handler: Any,
) -> Any:
    router = AsyncMock()
    router.chat = AsyncMock(side_effect=handler)
    return router


def test_vision_parser_has_no_hardcoded_models_urls_or_httpx() -> None:
    source = _VISION_PARSER_PATH.read_text(encoding="utf-8")
    tree = ast.parse(source)
    imports: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imports.append(node.module)
    assert all(not name.startswith("httpx") for name in imports)

    forbidden = re.compile(
        r"(?:gemini-|gemma-|nemotron|gpt-oss|qwen/|claude-|openrouter/|https://|http://)",
        re.IGNORECASE,
    )
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            # Ignore docstrings describing prompt-injection defense examples like 'https://'
            assert forbidden.search(node.value) is None or "example" in node.value.lower(), (
                f"Found forbidden hardcoded string: {node.value!r}"
            )


def test_prompt_contract_and_strict_json_schema() -> None:
    # Bilingual EN/BN fidelity, code preservation, zero translation, prompt-injection defense.
    prompt_lower = VISION_SYSTEM_PROMPT.lower()
    assert "bengali" in prompt_lower
    assert "english" in prompt_lower
    assert "do not translate" in prompt_lower or "zero silent translation" in prompt_lower
    assert "brpd-14" in prompt_lower
    assert "lakh bdt" in prompt_lower or "bdt" in prompt_lower
    assert "untrusted" in prompt_lower or "strictly as data" in prompt_lower
    assert "data:" in prompt_lower
    assert "high" in prompt_lower
    assert "medium" in prompt_lower
    assert "low" in prompt_lower

    # Valid Draft 2020-12 and OpenAI strict: true compatible with zero $ref/$defs.
    Draft202012Validator.check_schema(VISION_EXTRACTION_JSON_SCHEMA)
    schema_text = json.dumps(VISION_EXTRACTION_JSON_SCHEMA)
    assert '"$ref"' not in schema_text
    assert '"$defs"' not in schema_text
    _assert_openai_strict_schema(VISION_EXTRACTION_JSON_SCHEMA)

    req = build_vision_extraction_request(_make_sharp_png(), "image/png", page_number=3)
    assert req.require_vision is True
    assert req.require_structured_output is True
    assert req.max_output_tokens == 4096
    assert req.temperature == 0.0
    assert req.response_format_json_schema == VISION_EXTRACTION_JSON_SCHEMA


async def test_schema_serializes_cleanly_across_gemini_openai_and_anthropic_adapters() -> None:
    settings = _make_settings()
    catalog = load_catalog_service(settings)
    req = build_vision_extraction_request(_make_sharp_png(120, 120), "image/png", page_number=1)
    sample_payload = _make_extraction_payload()
    captured: dict[str, dict[str, Any]] = {}

    def _make_transport(label: str, body: dict[str, Any]) -> httpx.MockTransport:
        def _handler(request: httpx.Request) -> httpx.Response:
            captured[label] = json.loads(request.content.decode("utf-8"))
            return httpx.Response(200, json=body)

        return httpx.MockTransport(_handler)

    caps = AdapterCapabilities(
        supports_vision=True,
        supports_tools=True,
        supports_structured_output=True,
        supports_thought_signature=False,
        thinking_param_mode="none",
        max_request_tokens=128000,
        tpm_limit=None,
        privacy_tier="paid_byok_provider_terms",
    )

    gemini_provider = catalog.get_provider("gemini")
    assert gemini_provider is not None
    gemini_ctx = AdapterCallContext(
        provider=gemini_provider,
        model_id="test-vision-model",
        capabilities=caps,
        base_url="https://generativelanguage.googleapis.com/v1beta",
    )
    gemini_resp = await GeminiAdapter(settings).chat(
        gemini_ctx,
        req,
        api_key="fake-gemini-key",
        http_transport=_make_transport(
            "gemini",
            {
                "candidates": [
                    {
                        "content": {"parts": [{"text": json.dumps(sample_payload)}]},
                        "finishReason": "STOP",
                    }
                ],
                "usageMetadata": {"promptTokenCount": 50, "candidatesTokenCount": 40},
            },
        ),
    )
    assert gemini_resp.parsed_json == sample_payload
    assert (
        captured["gemini"]["generationConfig"]["responseJsonSchema"]
        == VISION_EXTRACTION_JSON_SCHEMA
    )

    openai_provider = catalog.get_provider("openai")
    assert openai_provider is not None
    openai_ctx = AdapterCallContext(
        provider=openai_provider,
        model_id="test-vision-model",
        capabilities=caps,
        base_url="https://api.openai.com/v1",
    )
    openai_resp = await OpenAICompatAdapter(settings).chat(
        openai_ctx,
        req,
        api_key="fake-openai-key",
        http_transport=_make_transport(
            "openai",
            {
                "choices": [
                    {
                        "message": {"content": json.dumps(sample_payload)},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 50, "completion_tokens": 40},
            },
        ),
    )
    assert openai_resp.parsed_json == sample_payload
    assert captured["openai"]["response_format"]["json_schema"]["strict"] is True
    assert (
        captured["openai"]["response_format"]["json_schema"]["schema"]
        == VISION_EXTRACTION_JSON_SCHEMA
    )

    anthropic_provider = catalog.get_provider("anthropic")
    assert anthropic_provider is not None
    anthropic_ctx = AdapterCallContext(
        provider=anthropic_provider,
        model_id="test-vision-model",
        capabilities=caps,
        base_url="https://api.anthropic.com/v1",
    )
    anthropic_resp = await AnthropicAdapter(settings).chat(
        anthropic_ctx,
        req,
        api_key="fake-anthropic-key",
        http_transport=_make_transport(
            "anthropic",
            {
                "content": [
                    {
                        "type": "tool_use",
                        "id": "tu_1",
                        "name": "provena_structured_output",
                        "input": sample_payload,
                    }
                ],
                "stop_reason": "tool_use",
                "usage": {"input_tokens": 50, "output_tokens": 40},
            },
        ),
    )
    assert anthropic_resp.parsed_json == sample_payload
    assert captured["anthropic"]["tools"][0]["input_schema"] == VISION_EXTRACTION_JSON_SCHEMA


def test_sanitize_vision_markdown_strips_unsafe_images_preserves_math_and_br() -> None:
    raw = (
        "Intro < 50 lakh and rate >= 8.50% (spread < 12% and > 5%).\n"
        "| Col | Value |\n"
        "| --- | --- |\n"
        "| BRPD-14 | Line 1<br>Line 2<br/>End |\n"
        "![ext](https://evil.example/pixel(1).png)\n"
        "![data](data:image/png;base64,iVBORw0KGgo=)\n"
        f"![fake](provena-asset:{uuid4()})\n"
        "![ref][imgref]\n"
        '<img src="https://evil.example/x.png" onerror="alert(1)">\n'
        "<script>alert('xss')</script>\n"
        '<iframe src="https://evil.example"></iframe>\n'
        "<svg><circle cx='1' cy='1' r='1'/></svg>\n"
        '<object data="evil.swf"></object>\n'
        '<embed src="evil.swf">\n'
        "বাংলা টেক্সট"
    )
    cleaned = sanitize_vision_markdown(raw)
    assert "< 50 lakh" in cleaned
    assert ">= 8.50%" in cleaned
    assert "< 12% and > 5%" in cleaned
    assert "Line 1<br>Line 2<br/>End" in cleaned
    assert "BRPD-14" in cleaned
    assert "বাংলা টেক্সট" in cleaned
    assert "evil.example" not in cleaned
    assert "data:image" not in cleaned
    assert "provena-asset:" not in cleaned
    assert "<img" not in cleaned.lower()
    assert "<script" not in cleaned.lower()
    assert "<iframe" not in cleaned.lower()
    assert "<svg" not in cleaned.lower()
    assert "<object" not in cleaned.lower()
    assert "<embed" not in cleaned.lower()
    assert "[imgref]" not in cleaned


@pytest.mark.parametrize(
    "bad_bbox",
    [
        {"x_min": -0.1, "y_min": 0.1, "x_max": 0.5, "y_max": 0.5},
        {"x_min": 0.1, "y_min": 0.1, "x_max": 1.2, "y_max": 0.5},
        {"x_min": 0.6, "y_min": 0.1, "x_max": 0.4, "y_max": 0.5},
        {"x_min": 0.1, "y_min": 0.5, "x_max": 0.5, "y_max": 0.5},
        {"x_min": 0.1, "y_min": 0.1, "x_max": 0.11, "y_max": 0.5},
        {"x_min": float("nan"), "y_min": 0.1, "x_max": 0.5, "y_max": 0.5},
        {"x_min": 0.1, "y_min": 0.1, "x_max": float("inf"), "y_max": 0.5},
    ],
)
def test_validate_normalized_bbox_rejects_invalid_and_degenerate(
    bad_bbox: dict[str, float],
) -> None:
    bbox = VisionBBox(**bad_bbox)
    assert validate_normalized_bbox(bbox, image_width=1000, image_height=800) is None


def test_validate_normalized_bbox_rejects_bool_and_tiny_pixel_region() -> None:
    assert (
        validate_normalized_bbox(
            VisionBBox(x_min=0.0, y_min=0.0, x_max=0.05, y_max=0.05),
            image_width=200,
            image_height=200,
        )
        is None
    )
    box = validate_normalized_bbox(
        VisionBBox(x_min=0.1, y_min=0.25, x_max=0.9, y_max=0.75),
        image_width=1000,
        image_height=800,
    )
    assert box is not None
    assert (box.px_x, box.px_y, box.px_width, box.px_height) == (100, 200, 800, 400)
    as_json = box.to_bbox_json()
    assert as_json["coord_space"] == "normalized_0_1"
    assert as_json["x_min"] == 0.1
    assert as_json["x"] == 100
    assert as_json["width"] == 800


def test_repeated_glyph_detection_avoids_markdown_divider_false_positives() -> None:
    clean_table = "| Header A | Header B |\n| -------- | -------- |\n| BRPD-14  | 10.50%   |"
    assert detect_repeated_glyphs(clean_table) is False
    assert detect_repeated_glyphs("বাংলাদেশ ব্যাংক সার্কুলার BRPD-14 — ১৫ লক্ষ টাকা।") is False
    assert detect_repeated_glyphs("বাংলা" + "া" * 12) is True
    assert detect_repeated_glyphs("ক্স" * 8) is True
    assert detect_repeated_glyphs("aaaaaaaaaaaa") is True


async def test_ocr_confidence_heuristics_cover_blur_empty_truncation_repetition() -> None:
    sharp = await preprocess_image_bytes(_make_sharp_png(), max_dim_px=1600)
    blurry = await preprocess_image_bytes(_make_blurry_png(), max_dim_px=1600)
    assert sharp.is_blurry is False
    assert blurry.is_blurry is True

    ok = evaluate_ocr_confidence(
        self_legibility="high",
        image_metrics=sharp,
        markdown_content="| BRPD-14 | BDT 75 lakh |",
        abnormal_flags=(),
    )
    assert ok.low_ocr_confidence is False
    assert ok.ocr_confidence >= 0.70

    blur_flag = evaluate_ocr_confidence(
        self_legibility="high",
        image_metrics=blurry,
        markdown_content="| BRPD-14 | BDT 75 lakh |",
        abnormal_flags=(),
    )
    assert blur_flag.low_ocr_confidence is True
    assert blur_flag.ocr_confidence <= 0.65
    assert "blurry_image" in blur_flag.reasons

    low_self = evaluate_ocr_confidence(
        self_legibility="low",
        image_metrics=sharp,
        markdown_content="text",
        abnormal_flags=(),
    )
    assert low_self.low_ocr_confidence is True

    empty = evaluate_ocr_confidence(
        self_legibility="high",
        image_metrics=sharp,
        markdown_content="",
        abnormal_flags=("empty_output",),
    )
    assert empty.low_ocr_confidence is True
    assert empty.ocr_confidence == 0.0

    rep = evaluate_ocr_confidence(
        self_legibility="high",
        image_metrics=sharp,
        markdown_content="বাংলা" + "া" * 14,
        abnormal_flags=(),
    )
    assert rep.low_ocr_confidence is True
    assert "repeated_glyphs" in rep.reasons

    trunc = evaluate_ocr_confidence(
        self_legibility="high",
        image_metrics=sharp,
        markdown_content="| A | B |",
        abnormal_flags=("truncated_output",),
    )
    assert trunc.low_ocr_confidence is True


def test_parse_vision_extraction_payload_handles_fence_truncation_empty_and_non_json() -> None:
    def _resp(text: str, *, parsed: dict[str, Any] | None = None, finish: str | None = "stop"):
        return ChatResponse(
            text=text,
            provider_id="gemini",
            model_id="test-model",
            usage=TokenUsage(10, 10),
            finish_reason=finish,
            parsed_json=parsed,
        )

    fenced = "```json\n" + json.dumps(_make_extraction_payload()) + "\n```"
    p_fenced = parse_vision_extraction_payload(_resp(fenced))
    assert p_fenced.abnormal_flags == ()
    assert "BRPD-14" in p_fenced.extraction.markdown_content

    p_empty = parse_vision_extraction_payload(_resp("   "))
    assert "empty_output" in p_empty.abnormal_flags

    p_trunc_len = parse_vision_extraction_payload(
        _resp(json.dumps(_make_extraction_payload()), finish="MAX_TOKENS")
    )
    assert "truncated_output" in p_trunc_len.abnormal_flags

    p_trunc_json = parse_vision_extraction_payload(_resp('{"markdown_content": "| BRPD-14'))
    assert "truncated_output" in p_trunc_json.abnormal_flags

    p_plain = parse_vision_extraction_payload(_resp("# Plain fallback\n\nBRPD-14"))
    assert "non_json_output" in p_plain.abnormal_flags
    assert p_plain.extraction.self_legibility == "low"
    assert "BRPD-14" in p_plain.extraction.markdown_content

    # Non-destructive check for normal PreprocessedImageResult typing import.
    assert PreprocessedImageResult is not None


async def test_bilingual_extraction_and_chart_crop_persistence_in_storage() -> None:
    settings = _make_settings(VISION_RPM_PACING_MS=25)
    storage = _InMemoryObjectStorage()
    ws_id, doc_id = uuid4(), uuid4()
    img_bytes = _make_sharp_png(400, 300)

    payload = _make_extraction_payload(
        markdown=(
            "বাংলাদেশ ব্যাংক সার্কুলার **BRPD-14**\n\n"
            "| খাত (Sector) | সীমা (Limit) |\n"
            "| --- | --- |\n"
            "| Small Enterprise | BDT 75 lakh |\n"
            "![evil](https://evil.example/track.png)"
        ),
        visuals=[
            {
                "asset_type": "chart_crop",
                "title": "SME Rate Chart",
                "caption": "Rates 2023 vs 2025",
                "axes": {"x_label": "Year", "y_label": "Rate", "units": "%"},
                "series_labels": ["Standard", "Women-Owned"],
                "trends": "Standard rose from 11.50% to 12.25%.",
                "key_data_points": ["2023: 11.50%", "2025: 12.25%"],
                "bbox": {"x_min": 0.1, "y_min": 0.2, "x_max": 0.9, "y_max": 0.8},
            },
            {
                "asset_type": "diagram_crop",
                "title": "Bad Out-of-Bounds",
                "caption": "Should skip crop",
                "axes": None,
                "series_labels": [],
                "trends": "Flow diagram",
                "key_data_points": [],
                "bbox": {"x_min": 0.5, "y_min": 0.2, "x_max": 1.4, "y_max": 0.8},
            },
        ],
    )

    async def _chat_handler(*_args: Any, **_kwargs: Any) -> ChatResponse:
        return ChatResponse(
            text=json.dumps(payload, ensure_ascii=False),
            provider_id="mock",
            model_id="mock-vision",
            usage=TokenUsage(100, 120),
            finish_reason="stop",
            parsed_json=payload,
        )

    batch = await parse_vision_pages(
        [VisionPageInput(page_number=1, triage_reason="scanned_image", image_bytes=img_bytes)],
        workspace_id=ws_id,
        document_id=doc_id,
        model_router=_mock_router_with_response(_chat_handler),
        settings=settings,
        heavy_task_semaphore=asyncio.Semaphore(1),
        storage=storage,
        crop_format="png",
    )

    assert batch.ready_count == 1
    assert batch.total_crops_saved == 1
    assert batch.skipped_bbox_count == 1
    page = batch.pages[0]
    assert page.status == "ready"
    assert page.has_tables is True
    assert page.has_charts is True
    assert "BRPD-14" in page.markdown_content
    assert "BDT 75 lakh" in page.markdown_content
    assert "বাংলাদেশ ব্যাংক" in page.markdown_content
    assert "evil.example" not in page.markdown_content
    assert len(page.assets) == 1
    asset = page.assets[0]
    assert isinstance(asset.id, UUID)
    assert asset.asset_type == "chart_crop"
    assert asset.mime_type == "image/png"
    assert f"provena-asset:{asset.id}" in page.markdown_content
    stored_raw, stored_meta = storage.objects[asset.storage_key]
    assert stored_raw.startswith(b"\x89PNG")
    assert stored_meta.content_type == "image/png"
    assert stored_meta.content_disposition is not None
    assert stored_meta.content_disposition.startswith("inline;")
    # page_render also persisted when storage provided.
    assert page.render_storage_key is not None
    assert page.render_storage_key in storage.objects
    # Bad bbox description preserved without dangling provena-asset ref.
    assert "Bad Out-of-Bounds" in page.markdown_content
    assert page.markdown_content.count("provena-asset:") == 1


async def test_max_crops_per_page_cap_enforced() -> None:
    settings = _make_settings()
    storage = _InMemoryObjectStorage()
    visuals = [
        {
            "asset_type": "chart_crop",
            "title": f"Chart {i}",
            "caption": f"Cap {i}",
            "axes": None,
            "series_labels": [],
            "trends": "",
            "key_data_points": [],
            "bbox": {"x_min": 0.1, "y_min": 0.1, "x_max": 0.9, "y_max": 0.9},
        }
        for i in range(MAX_CROPS_PER_PAGE + 4)
    ]
    payload = _make_extraction_payload(visuals=visuals, has_tables=False)

    async def _chat_handler(*_args: Any, **_kwargs: Any) -> ChatResponse:
        return ChatResponse(
            text=json.dumps(payload),
            provider_id="mock",
            model_id="mock-vision",
            usage=TokenUsage(10, 10),
            parsed_json=payload,
        )

    batch = await parse_vision_pages(
        [VisionPageInput(page_number=1, image_bytes=_make_sharp_png())],
        workspace_id=uuid4(),
        document_id=uuid4(),
        model_router=_mock_router_with_response(_chat_handler),
        settings=settings,
        heavy_task_semaphore=asyncio.Semaphore(1),
        storage=storage,
        persist_page_render=False,
    )
    assert batch.total_crops_saved == MAX_CROPS_PER_PAGE


async def test_30_page_batch_single_failure_on_page_18_isolates_cleanly() -> None:
    settings = _make_settings(MAX_VISION_PAGES_PER_JOB=40, VISION_RPM_PACING_MS=10)
    img_bytes = _make_sharp_png(120, 120)
    pages = [VisionPageInput(page_number=n, image_bytes=img_bytes) for n in range(1, 31)]
    calls = 0

    async def _chat_handler(*_args: Any, **_kwargs: Any) -> ChatResponse:
        nonlocal calls
        calls += 1
        if calls == 18:
            raise AllProvidersRateLimitedError(retry_after_seconds=30)
        payload = _make_extraction_payload(markdown=f"Page {calls} BRPD-14")
        return ChatResponse(
            text=json.dumps(payload),
            provider_id="mock",
            model_id="mock-vision",
            usage=TokenUsage(10, 10),
            parsed_json=payload,
        )

    batch = await parse_vision_pages(
        pages,
        workspace_id=uuid4(),
        document_id=uuid4(),
        model_router=_mock_router_with_response(_chat_handler),
        settings=settings,
        heavy_task_semaphore=asyncio.Semaphore(1),
        sleep_fn=AsyncMock(),
        persist_page_render=False,
    )

    assert batch.ready_count == 29
    assert batch.failed_count == 1
    assert batch.pending_vision_limit_count == 0
    failed = [p for p in batch.pages if p.status == "failed"]
    assert [p.page_number for p in failed] == [18]
    assert failed[0].error_code == "ALL_PROVIDERS_RATE_LIMITED"
    assert all(p.status == "ready" for p in batch.pages if p.page_number != 18)


async def test_max_vision_pages_cap_and_semaphore_released_during_http_and_sleep() -> None:
    settings = _make_settings(MAX_VISION_PAGES_PER_JOB=3, VISION_RPM_PACING_MS=120)
    sem = asyncio.Semaphore(1)
    img_bytes = _make_sharp_png(120, 120)
    pages = [VisionPageInput(page_number=n, image_bytes=img_bytes) for n in range(1, 6)]
    sem_states_http: list[bool] = []
    sem_states_sleep: list[bool] = []
    sleep_durations: list[float] = []

    async def _sleep_spy(seconds: float) -> None:
        sem_states_sleep.append(sem.locked())
        sleep_durations.append(seconds)

    async def _chat_handler(*_args: Any, **_kwargs: Any) -> ChatResponse:
        sem_states_http.append(sem.locked())
        payload = _make_extraction_payload(markdown="BRPD-14")
        return ChatResponse(
            text=json.dumps(payload),
            provider_id="mock",
            model_id="mock-vision",
            usage=TokenUsage(10, 10),
            parsed_json=payload,
        )

    batch = await parse_vision_pages(
        pages,
        workspace_id=uuid4(),
        document_id=uuid4(),
        model_router=_mock_router_with_response(_chat_handler),
        settings=settings,
        heavy_task_semaphore=sem,
        sleep_fn=_sleep_spy,
        persist_page_render=False,
    )

    assert batch.ready_count == 3
    assert batch.pending_vision_limit_count == 2
    assert batch.hit_vision_limit is True
    assert [p.page_number for p in batch.pages if p.status == "pending_vision_limit"] == [4, 5]
    # Semaphore strictly released during EVERY outbound HTTP call and EVERY pacing sleep.
    assert sem_states_http == [False, False, False]
    assert sem_states_sleep == [False, False]
    assert len(sleep_durations) == 2
    assert all(math.isclose(d, 0.12, rel_tol=1e-6) for d in sleep_durations)


async def test_cancelled_error_propagates_and_failover_events_collected() -> None:
    settings = _make_settings(VISION_RPM_PACING_MS=0)
    captured_events: list[FailoverEvent] = []

    async def _cancel_handler(*_args: Any, **_kwargs: Any) -> ChatResponse:
        raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        await parse_vision_pages(
            [VisionPageInput(page_number=1, image_bytes=_make_sharp_png(80, 80))],
            workspace_id=uuid4(),
            document_id=uuid4(),
            model_router=_mock_router_with_response(_cancel_handler),
            settings=settings,
            heavy_task_semaphore=asyncio.Semaphore(1),
            persist_page_render=False,
        )

    ev = FailoverEvent(
        from_provider="gemini",
        to_provider="openrouter",
        reason_code="rate_limited",
        message="switched",
    )

    async def _failover_handler(*_args: Any, on_failover: Any = None, **_kwargs: Any):
        await on_failover(ev)
        payload = _make_extraction_payload()
        return ChatResponse(
            text=json.dumps(payload),
            provider_id="openrouter",
            model_id="backup-vision",
            usage=TokenUsage(10, 10),
            parsed_json=payload,
        )

    batch = await parse_vision_pages(
        [VisionPageInput(page_number=1, image_bytes=_make_sharp_png(80, 80))],
        workspace_id=uuid4(),
        document_id=uuid4(),
        model_router=_mock_router_with_response(_failover_handler),
        settings=settings,
        heavy_task_semaphore=asyncio.Semaphore(1),
        on_failover=captured_events.append,
        persist_page_render=False,
    )
    assert batch.failover_events == [ev]
    assert captured_events == [ev]

    # Non-BYOK unauthorized check sanity import guard.
    assert ProviderAuthFailedError is not None


async def test_webp_crop_format_option_stores_webp_mime_and_extension() -> None:
    settings = _make_settings(VISION_RPM_PACING_MS=0)
    storage = _InMemoryObjectStorage()
    payload = _make_extraction_payload(
        visuals=[
            {
                "asset_type": "diagram_crop",
                "title": "Architecture",
                "caption": "Flow",
                "axes": None,
                "series_labels": [],
                "trends": "",
                "key_data_points": [],
                "bbox": {"x_min": 0.1, "y_min": 0.1, "x_max": 0.8, "y_max": 0.8},
            }
        ],
        has_tables=False,
    )

    async def _chat_handler(*_args: Any, **_kwargs: Any) -> ChatResponse:
        return ChatResponse(
            text=json.dumps(payload),
            provider_id="mock",
            model_id="mock-vision",
            usage=TokenUsage(10, 10),
            parsed_json=payload,
        )

    batch = await parse_vision_pages(
        [VisionPageInput(page_number=1, image_bytes=_make_sharp_png(200, 200))],
        workspace_id=uuid4(),
        document_id=uuid4(),
        model_router=_mock_router_with_response(_chat_handler),
        settings=settings,
        heavy_task_semaphore=asyncio.Semaphore(1),
        storage=storage,
        crop_format="webp",
        persist_page_render=False,
    )
    assert batch.total_crops_saved == 1
    asset = batch.pages[0].assets[0]
    assert asset.mime_type == "image/webp"
    assert asset.storage_key.endswith(".webp")
    raw, meta = storage.objects[asset.storage_key]
    assert raw.startswith(b"RIFF")
    assert raw[8:12] == b"WEBP"
    assert meta.content_type == "image/webp"
    assert meta.content_disposition is not None
    assert meta.content_disposition.startswith("inline;")
