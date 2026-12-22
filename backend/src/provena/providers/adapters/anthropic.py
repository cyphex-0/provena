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
    ProviderCallError,
    StreamChunk,
    TokenUsage,
    ToolCall,
    check_chat_request_capabilities,
    elapsed_ms,
    ensure_ok_response,
    iter_sse_events,
    parse_json_response,
    validate_adapter_base_url,
)
from provena.providers.credentials import build_auth_headers

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from provena.core.config import Settings
    from provena.core.http_client import HostResolver

_STRUCTURED_TOOL_NAME = "provena_structured_output"


def _serialize_anthropic_message(msg: ChatMessage) -> dict[str, Any]:
    if msg.role == "tool":
        return {
            "role": "user",
            "content": [
                {
                    "type": "tool_result",
                    "tool_use_id": msg.tool_call_id or "",
                    "content": msg.content,
                }
            ],
        }
    if msg.role == "assistant":
        blocks: list[dict[str, Any]] = []
        if msg.content:
            blocks.append({"type": "text", "text": msg.content})
        blocks.extend(
            {
                "type": "tool_use",
                "id": tc.id,
                "name": tc.name,
                "input": tc.arguments,
            }
            for tc in msg.tool_calls
        )
        return {"role": "assistant", "content": blocks or [{"type": "text", "text": ""}]}

    if msg.images:
        user_blocks: list[dict[str, Any]] = []
        if msg.content:
            user_blocks.append({"type": "text", "text": msg.content})
        user_blocks.extend(
            {
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": img.mime_type,
                    "data": base64.b64encode(img.data).decode("ascii"),
                },
            }
            for img in msg.images
        )
        return {"role": "user", "content": user_blocks}

    return {"role": "user", "content": msg.content}


def _apply_anthropic_tools(
    payload: dict[str, Any],
    ctx: AdapterCallContext,
    request: ChatRequest,
) -> None:
    if (
        request.response_format_json_schema is not None
        and ctx.capabilities.supports_structured_output
    ):
        payload["tools"] = [
            {
                "name": _STRUCTURED_TOOL_NAME,
                "description": "Return the structured JSON answer strictly matching the schema.",
                "input_schema": request.response_format_json_schema,
            }
        ]
        payload["tool_choice"] = {"type": "tool", "name": _STRUCTURED_TOOL_NAME}
    elif request.tools and ctx.capabilities.supports_tools:
        payload["tools"] = [
            {
                "name": tool.name,
                "description": tool.description,
                "input_schema": tool.parameters_schema,
            }
            for tool in request.tools
        ]


def _build_payload(
    ctx: AdapterCallContext,
    request: ChatRequest,
    *,
    stream: bool,
) -> dict[str, Any]:
    system_texts: list[str] = []
    messages: list[dict[str, Any]] = []
    for msg in request.messages:
        if msg.role == "system":
            if msg.content:
                system_texts.append(msg.content)
        else:
            messages.append(_serialize_anthropic_message(msg))

    payload: dict[str, Any] = {
        "model": ctx.model_id,
        "messages": messages,
        "max_tokens": request.max_output_tokens,
    }
    if system_texts:
        payload["system"] = "\n\n".join(system_texts)
    if request.stop:
        payload["stop_sequences"] = list(request.stop)

    thinking_enabled = (
        ctx.capabilities.thinking_param_mode == "thinking_budget"
        and request.thinking_budget_tokens is not None
    )
    if thinking_enabled and request.thinking_budget_tokens is not None:
        payload["thinking"] = {"type": "enabled", "budget_tokens": request.thinking_budget_tokens}
    elif request.temperature is not None:
        payload["temperature"] = request.temperature

    _apply_anthropic_tools(payload, ctx, request)
    if stream:
        payload["stream"] = True
    return payload


def _parse_content_blocks(
    blocks: list[Any],
) -> tuple[str, tuple[ToolCall, ...], dict[str, Any] | list[Any] | None]:
    texts: list[str] = []
    tool_calls: list[ToolCall] = []
    structured_json: dict[str, Any] | list[Any] | None = None

    for idx, block in enumerate(blocks):
        if not isinstance(block, dict):
            continue
        btype = block.get("type")
        if btype == "text" and isinstance(block.get("text"), str):
            texts.append(block["text"])
        elif btype == "tool_use":
            name = block.get("name")
            raw_input = block.get("input")
            if not isinstance(name, str) or not name:
                continue
            args = raw_input if isinstance(raw_input, dict) else {}
            if name == _STRUCTURED_TOOL_NAME:
                structured_json = args
                texts.append(json.dumps(args, ensure_ascii=False))
            else:
                tool_calls.append(
                    ToolCall(
                        id=str(block.get("id") or f"tu_{idx}"),
                        name=name,
                        arguments=args,
                    )
                )
    return "".join(texts), tuple(tool_calls), structured_json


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


class AnthropicAdapter(ChatAdapter):
    """Config-driven Anthropic Messages API adapter (streaming, Vision, forced-tool JSON)."""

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
        url = f"{base_url}/messages"
        headers = build_auth_headers(ctx.provider, api_key)
        payload = _build_payload(ctx, request, stream=False)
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
        raw_content = data.get("content")
        if not isinstance(raw_content, list):
            raise ProviderCallError(
                provider_id=ctx.provider.id,
                model_id=ctx.model_id,
                reason_code="invalid_response",
                message="Anthropic response missing 'content' blocks.",
                retryable=True,
                triggers_cooldown=False,
            )
        text, tool_calls, structured_json = _parse_content_blocks(raw_content)
        if structured_json is None and request.response_mime_json and text:
            try:
                candidate = json.loads(text)
            except ValueError:
                candidate = None
            if isinstance(candidate, (dict, list)):
                structured_json = candidate
        raw_usage = data.get("usage")
        usage_raw = raw_usage if isinstance(raw_usage, dict) else {}
        usage = TokenUsage(
            input_tokens=max(0, int(usage_raw.get("input_tokens") or 0)),
            output_tokens=max(0, int(usage_raw.get("output_tokens") or 0)),
        )
        stop_reason = str(data["stop_reason"]) if data.get("stop_reason") is not None else None
        return ChatResponse(
            text=text,
            provider_id=ctx.provider.id,
            model_id=ctx.model_id,
            usage=usage,
            finish_reason=stop_reason,
            tool_calls=tool_calls,
            parsed_json=structured_json,
            latency_ms=elapsed_ms(start),
        )

    def _process_stream_event(
        self,
        ctx: AdapterCallContext,
        etype: str,
        event_obj: dict[str, Any],
    ) -> tuple[str | None, int | None, int | None, str | None, bool]:
        if etype == "error":
            raise ProviderCallError(
                provider_id=ctx.provider.id,
                model_id=ctx.model_id,
                reason_code="provider_5xx",
                message="Anthropic stream returned an error event.",
                retryable=True,
                triggers_cooldown=True,
            )
        if etype == "message_start":
            msg = event_obj.get("message")
            usage_d = msg.get("usage") if isinstance(msg, dict) else None
            if isinstance(usage_d, dict):
                return None, max(0, int(usage_d.get("input_tokens") or 0)), None, None, False
        elif etype == "content_block_delta":
            delta = event_obj.get("delta")
            if isinstance(delta, dict) and delta.get("type") == "text_delta":
                text = delta.get("text")
                if isinstance(text, str) and text:
                    return text, None, None, None, False
        elif etype == "message_delta":
            delta = event_obj.get("delta")
            new_stop = (
                str(delta["stop_reason"])
                if isinstance(delta, dict) and delta.get("stop_reason") is not None
                else None
            )
            usage_d = event_obj.get("usage")
            out_tok = (
                max(0, int(usage_d.get("output_tokens") or 0))
                if isinstance(usage_d, dict)
                else None
            )
            return None, None, out_tok, new_stop, False
        elif etype == "message_stop":
            return None, None, None, None, True
        return None, None, None, None, False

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
        url = f"{base_url}/messages"
        headers = build_auth_headers(ctx.provider, api_key)
        payload = _build_payload(ctx, request, stream=True)
        input_tokens = 0
        output_tokens = 0
        stop_reason: str | None = None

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
                    async for event_name, raw_data in iter_sse_events(response):
                        try:
                            event_obj = json.loads(raw_data)
                        except ValueError:
                            continue
                        if not isinstance(event_obj, dict):
                            continue
                        etype = event_name or str(event_obj.get("type") or "")
                        delta_text, in_tok, out_tok, new_stop, stopped = self._process_stream_event(
                            ctx, etype, event_obj
                        )
                        if in_tok is not None:
                            input_tokens = in_tok
                        if out_tok is not None:
                            output_tokens = out_tok
                        if new_stop is not None:
                            stop_reason = new_stop
                        if delta_text:
                            yield StreamChunk(delta_text=delta_text)
                        if stopped:
                            break
            except (httpx.TimeoutException, httpx.HTTPError) as exc:
                raise _transport_error(
                    exc, provider_id=ctx.provider.id, model_id=ctx.model_id
                ) from exc

        yield StreamChunk(
            finish_reason=stop_reason,
            usage=TokenUsage(input_tokens=input_tokens, output_tokens=output_tokens),
            is_final=True,
        )
