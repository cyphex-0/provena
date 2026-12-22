from __future__ import annotations

import base64
import json
import time
from typing import TYPE_CHECKING, Any

import httpx

from provena.core.http_client import create_ssrf_safe_client
from provena.core.logging import registered_secret
from provena.providers.adapters.base import (
    AdapterCallContext,
    ChatAdapter,
    ChatMessage,
    ChatRequest,
    ChatResponse,
    EmbeddingAdapter,
    EmbeddingRequest,
    EmbeddingResponse,
    ProviderCallError,
    StreamChunk,
    TokenUsage,
    ToolCall,
    batch_items,
    check_chat_request_capabilities,
    elapsed_ms,
    ensure_ok_response,
    iter_sse_data_lines,
    parse_json_response,
    truncate_and_normalize_vector,
    validate_adapter_base_url,
)
from provena.providers.credentials import build_auth_headers

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from provena.core.config import Settings
    from provena.core.http_client import HostResolver


def _serialize_message(msg: ChatMessage) -> dict[str, Any]:
    if msg.role == "tool":
        return {
            "role": "tool",
            "tool_call_id": msg.tool_call_id or "",
            "content": msg.content,
        }
    if msg.images:
        content_parts: list[dict[str, Any]] = []
        if msg.content:
            content_parts.append({"type": "text", "text": msg.content})
        for img in msg.images:
            b64 = base64.b64encode(img.data).decode("ascii")
            content_parts.append(
                {
                    "type": "image_url",
                    "image_url": {"url": f"data:{img.mime_type};base64,{b64}"},
                }
            )
        return {"role": msg.role, "content": content_parts}

    out: dict[str, Any] = {"role": msg.role, "content": msg.content}
    if msg.role == "assistant" and msg.tool_calls:
        out["tool_calls"] = [
            {
                "id": tc.id,
                "type": "function",
                "function": {
                    "name": tc.name,
                    "arguments": json.dumps(tc.arguments, ensure_ascii=False),
                },
            }
            for tc in msg.tool_calls
        ]
    return out


def _build_chat_payload(
    ctx: AdapterCallContext,
    request: ChatRequest,
    *,
    settings: Settings,
    stream: bool,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "model": ctx.model_id,
        "messages": [_serialize_message(m) for m in request.messages],
        "max_tokens": request.max_output_tokens,
    }
    if request.temperature is not None:
        payload["temperature"] = request.temperature
    if request.stop:
        payload["stop"] = list(request.stop)
    if request.tools and ctx.capabilities.supports_tools:
        payload["tools"] = [
            {
                "type": "function",
                "function": {
                    "name": tool.name,
                    "description": tool.description,
                    "parameters": tool.parameters_schema,
                },
            }
            for tool in request.tools
        ]
    if (
        request.response_format_json_schema is not None
        and ctx.capabilities.supports_structured_output
    ):
        payload["response_format"] = {
            "type": "json_schema",
            "json_schema": {
                "name": "provena_response",
                "strict": True,
                "schema": request.response_format_json_schema,
            },
        }
    elif request.response_mime_json:
        payload["response_format"] = {"type": "json_object"}

    if ctx.provider.supports_data_collection_deny and (
        ctx.data_collection_deny or settings.OPENROUTER_DATA_COLLECTION_DENY
    ):
        payload["provider"] = {"data_collection": "deny"}

    if stream:
        payload["stream"] = True
        payload["stream_options"] = {"include_usage": True}
    return payload


def _parse_tool_calls(raw_calls: Any) -> tuple[ToolCall, ...]:
    if not isinstance(raw_calls, list):
        return ()
    parsed: list[ToolCall] = []
    for idx, item in enumerate(raw_calls):
        if not isinstance(item, dict):
            continue
        raw_fn = item.get("function")
        fn = raw_fn if isinstance(raw_fn, dict) else {}
        name = fn.get("name")
        if not isinstance(name, str) or not name:
            continue
        raw_args = fn.get("arguments")
        args: dict[str, Any]
        if isinstance(raw_args, dict):
            args = raw_args
        elif isinstance(raw_args, str) and raw_args.strip():
            try:
                loaded = json.loads(raw_args)
            except ValueError:
                loaded = {}
            args = loaded if isinstance(loaded, dict) else {}
        else:
            args = {}
        parsed.append(ToolCall(id=str(item.get("id") or f"call_{idx}"), name=name, arguments=args))
    return tuple(parsed)


def _parse_usage(data: dict[str, Any]) -> TokenUsage:
    usage = data.get("usage")
    if not isinstance(usage, dict):
        return TokenUsage()
    prompt = int(usage.get("prompt_tokens") or 0)
    completion = int(usage.get("completion_tokens") or 0)
    return TokenUsage(input_tokens=max(0, prompt), output_tokens=max(0, completion))


def _transport_error(
    exc: Exception,
    *,
    provider_id: str,
    model_id: str,
) -> ProviderCallError:
    if isinstance(exc, httpx.TimeoutException):
        return ProviderCallError(
            provider_id=provider_id,
            model_id=model_id,
            reason_code="timeout",
            message=f"Provider '{provider_id}' request timed out.",
            retryable=True,
            triggers_cooldown=True,
        )
    return ProviderCallError(
        provider_id=provider_id,
        model_id=model_id,
        reason_code="connection_error",
        message=f"Provider '{provider_id}' connection failed.",
        retryable=True,
        triggers_cooldown=True,
    )


def _parse_json_output(text: str, request: ChatRequest) -> dict[str, Any] | list[Any] | None:
    if not text or (request.response_format_json_schema is None and not request.response_mime_json):
        return None
    try:
        parsed = json.loads(text)
    except ValueError:
        return None
    if isinstance(parsed, (dict, list)):
        return parsed
    return None


class OpenAICompatAdapter(ChatAdapter, EmbeddingAdapter):
    """Unified adapter for OpenRouter, Groq, OpenAI, and SSRF-safe Custom OpenAI-compat APIs."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    async def chat(
        self,
        ctx: AdapterCallContext,
        request: ChatRequest,
        *,
        api_key: str,
        http_transport: httpx.AsyncBaseTransport | None = None,
        resolver: HostResolver | None = None,
    ) -> ChatResponse:
        check_chat_request_capabilities(ctx, request)
        base_url = validate_adapter_base_url(ctx, settings=self._settings)
        url = f"{base_url}/chat/completions"
        headers = build_auth_headers(ctx.provider, api_key)
        payload = _build_chat_payload(ctx, request, settings=self._settings, stream=False)
        start = time.perf_counter()

        with registered_secret(api_key):
            try:
                async with create_ssrf_safe_client(
                    allow_private=self._settings.ALLOW_PRIVATE_CUSTOM_ENDPOINTS,
                    allow_http=self._settings.ALLOW_HTTP_CUSTOM_ENDPOINTS,
                    connect_timeout=ctx.connect_timeout,
                    read_timeout=ctx.read_timeout,
                    resolver=resolver,
                    transport=http_transport,
                ) as client:
                    response = await client.post(url, headers=headers, json=payload)
            except (httpx.TimeoutException, httpx.HTTPError) as exc:
                raise _transport_error(
                    exc, provider_id=ctx.provider.id, model_id=ctx.model_id
                ) from exc

        ensure_ok_response(response, provider_id=ctx.provider.id, model_id=ctx.model_id)
        data = parse_json_response(response, provider_id=ctx.provider.id, model_id=ctx.model_id)
        choices = data.get("choices")
        if not isinstance(choices, list) or not choices:
            raise ProviderCallError(
                provider_id=ctx.provider.id,
                model_id=ctx.model_id,
                reason_code="invalid_response",
                message="Provider returned no choices.",
                retryable=True,
                triggers_cooldown=False,
            )
        first = choices[0] if isinstance(choices[0], dict) else {}
        raw_msg = first.get("message")
        message = raw_msg if isinstance(raw_msg, dict) else {}
        raw_content = message.get("content")
        text = raw_content if isinstance(raw_content, str) else ""
        finish_reason = (
            str(first["finish_reason"]) if first.get("finish_reason") is not None else None
        )
        return ChatResponse(
            text=text,
            provider_id=ctx.provider.id,
            model_id=ctx.model_id,
            usage=_parse_usage(data),
            finish_reason=finish_reason,
            tool_calls=_parse_tool_calls(message.get("tool_calls")),
            parsed_json=_parse_json_output(text, request),
            latency_ms=elapsed_ms(start),
        )

    async def stream_chat(
        self,
        ctx: AdapterCallContext,
        request: ChatRequest,
        *,
        api_key: str,
        http_transport: httpx.AsyncBaseTransport | None = None,
        resolver: HostResolver | None = None,
    ) -> AsyncIterator[StreamChunk]:
        check_chat_request_capabilities(ctx, request)
        base_url = validate_adapter_base_url(ctx, settings=self._settings)
        url = f"{base_url}/chat/completions"
        headers = build_auth_headers(ctx.provider, api_key)
        payload = _build_chat_payload(ctx, request, settings=self._settings, stream=True)
        last_usage: TokenUsage | None = None
        last_finish: str | None = None

        with registered_secret(api_key):
            try:
                async with (
                    create_ssrf_safe_client(
                        allow_private=self._settings.ALLOW_PRIVATE_CUSTOM_ENDPOINTS,
                        allow_http=self._settings.ALLOW_HTTP_CUSTOM_ENDPOINTS,
                        connect_timeout=ctx.connect_timeout,
                        read_timeout=ctx.read_timeout,
                        resolver=resolver,
                        transport=http_transport,
                    ) as client,
                    client.stream("POST", url, headers=headers, json=payload) as response,
                ):
                    ensure_ok_response(response, provider_id=ctx.provider.id, model_id=ctx.model_id)
                    async for raw_data in iter_sse_data_lines(response):
                        if raw_data == "[DONE]":
                            break
                        try:
                            event_obj = json.loads(raw_data)
                        except ValueError:
                            continue
                        if not isinstance(event_obj, dict):
                            continue
                        if isinstance(event_obj.get("usage"), dict):
                            last_usage = _parse_usage(event_obj)
                        choices = event_obj.get("choices")
                        if not isinstance(choices, list) or not choices:
                            continue
                        first = choices[0] if isinstance(choices[0], dict) else {}
                        if first.get("finish_reason") is not None:
                            last_finish = str(first["finish_reason"])
                        raw_delta = first.get("delta")
                        delta = raw_delta if isinstance(raw_delta, dict) else {}
                        content = delta.get("content")
                        delta_text = content if isinstance(content, str) else ""
                        if delta_text:
                            yield StreamChunk(
                                delta_text=delta_text,
                                finish_reason=last_finish,
                                usage=last_usage,
                            )
            except (httpx.TimeoutException, httpx.HTTPError) as exc:
                raise _transport_error(
                    exc, provider_id=ctx.provider.id, model_id=ctx.model_id
                ) from exc

        yield StreamChunk(finish_reason=last_finish, usage=last_usage, is_final=True)

    async def embed(
        self,
        ctx: AdapterCallContext,
        request: EmbeddingRequest,
        *,
        api_key: str,
        http_transport: httpx.AsyncBaseTransport | None = None,
        resolver: HostResolver | None = None,
    ) -> EmbeddingResponse:
        base_url = validate_adapter_base_url(ctx, settings=self._settings)
        url = f"{base_url}/embeddings"
        headers = build_auth_headers(ctx.provider, api_key)
        profile = request.profile
        batches = batch_items(request.texts, profile.batch_size)
        start = time.perf_counter()
        all_vectors: list[list[float]] = []
        total_input_tokens = 0

        with registered_secret(api_key):
            try:
                async with create_ssrf_safe_client(
                    allow_private=self._settings.ALLOW_PRIVATE_CUSTOM_ENDPOINTS,
                    allow_http=self._settings.ALLOW_HTTP_CUSTOM_ENDPOINTS,
                    connect_timeout=ctx.connect_timeout,
                    read_timeout=ctx.read_timeout,
                    resolver=resolver,
                    transport=http_transport,
                ) as client:
                    for batch in batches:
                        payload: dict[str, Any] = {"model": ctx.model_id, "input": batch}
                        if profile.mrl_truncate_to is not None:
                            payload["dimensions"] = profile.mrl_truncate_to
                        response = await client.post(url, headers=headers, json=payload)
                        ensure_ok_response(
                            response, provider_id=ctx.provider.id, model_id=ctx.model_id
                        )
                        data = parse_json_response(
                            response, provider_id=ctx.provider.id, model_id=ctx.model_id
                        )
                        raw_items = data.get("data")
                        if not isinstance(raw_items, list) or len(raw_items) != len(batch):
                            raise ProviderCallError(
                                provider_id=ctx.provider.id,
                                model_id=ctx.model_id,
                                reason_code="invalid_response",
                                message="Embedding response count did not match input batch.",
                                retryable=True,
                                triggers_cooldown=False,
                            )
                        try:
                            sorted_items = sorted(raw_items, key=lambda x: int(x["index"]))
                        except (KeyError, TypeError, ValueError) as exc:
                            raise ProviderCallError(
                                provider_id=ctx.provider.id,
                                model_id=ctx.model_id,
                                reason_code="invalid_response",
                                message="Embedding response entries missing valid 'index'.",
                                retryable=True,
                                triggers_cooldown=False,
                            ) from exc
                        for item in sorted_items:
                            raw_vec = item.get("embedding") if isinstance(item, dict) else None
                            if not isinstance(raw_vec, list):
                                raise ProviderCallError(
                                    provider_id=ctx.provider.id,
                                    model_id=ctx.model_id,
                                    reason_code="invalid_response",
                                    message="Embedding response entry missing 'embedding'.",
                                    retryable=True,
                                    triggers_cooldown=False,
                                )
                            all_vectors.append(
                                truncate_and_normalize_vector(
                                    raw_vec,
                                    native_dims=profile.native_dims,
                                    target_dims=profile.indexed_dims,
                                    mrl_truncate_to=profile.mrl_truncate_to,
                                    normalization_mode=profile.normalization_mode,
                                    provider_id=ctx.provider.id,
                                    model_id=ctx.model_id,
                                )
                            )
                        usage = data.get("usage")
                        if isinstance(usage, dict):
                            total_input_tokens += max(0, int(usage.get("prompt_tokens") or 0))
            except (httpx.TimeoutException, httpx.HTTPError) as exc:
                raise _transport_error(
                    exc, provider_id=ctx.provider.id, model_id=ctx.model_id
                ) from exc

        return EmbeddingResponse(
            vectors=all_vectors,
            dimensions=profile.indexed_dims,
            provider_id=ctx.provider.id,
            model_id=ctx.model_id,
            space_key=profile.space_key,
            usage=TokenUsage(input_tokens=total_input_tokens, output_tokens=0),
            latency_ms=elapsed_ms(start),
        )
