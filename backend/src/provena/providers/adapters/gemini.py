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


def _build_assistant_parts(
    msg: ChatMessage,
    *,
    include_thought_signature: bool,
) -> list[dict[str, Any]]:
    parts: list[dict[str, Any]] = []
    if msg.content:
        text_part: dict[str, Any] = {"text": msg.content}
        if include_thought_signature and msg.thought_signature:
            text_part["thoughtSignature"] = msg.thought_signature
        parts.append(text_part)
    for tc in msg.tool_calls:
        call_part: dict[str, Any] = {
            "functionCall": {
                "name": tc.name,
                "args": tc.arguments,
            }
        }
        if include_thought_signature and tc.thought_signature:
            call_part["thoughtSignature"] = tc.thought_signature
        parts.append(call_part)
    return parts


def _build_user_or_tool_parts(msg: ChatMessage) -> tuple[str, list[dict[str, Any]]]:
    if msg.role == "tool":
        try:
            response_obj: Any = json.loads(msg.content) if msg.content else {}
        except ValueError:
            response_obj = {"result": msg.content}
        if not isinstance(response_obj, dict):
            response_obj = {"result": response_obj}
        return "user", [
            {
                "functionResponse": {
                    "name": msg.tool_call_id or "tool",
                    "response": response_obj,
                }
            }
        ]
    parts: list[dict[str, Any]] = []
    if msg.content:
        parts.append({"text": msg.content})
    parts.extend(
        {
            "inlineData": {
                "mimeType": img.mime_type,
                "data": base64.b64encode(img.data).decode("ascii"),
            }
        }
        for img in msg.images
    )
    return "user", parts


def _build_generation_config(ctx: AdapterCallContext, request: ChatRequest) -> dict[str, Any]:
    config: dict[str, Any] = {"maxOutputTokens": request.max_output_tokens}
    if request.temperature is not None:
        config["temperature"] = request.temperature
    if request.stop:
        config["stopSequences"] = list(request.stop)

    mode = ctx.capabilities.thinking_param_mode
    if mode == "thinking_level" and request.thinking_level:
        config["thinkingConfig"] = {"thinkingLevel": request.thinking_level}
    elif mode == "thinking_budget" and request.thinking_budget_tokens is not None:
        config["thinkingConfig"] = {"thinkingBudget": request.thinking_budget_tokens}

    if (
        request.response_format_json_schema is not None
        and ctx.capabilities.supports_structured_output
    ):
        config["responseMimeType"] = "application/json"
        config["responseJsonSchema"] = request.response_format_json_schema
    elif request.response_mime_json:
        config["responseMimeType"] = "application/json"
    return config


def _build_chat_payload(ctx: AdapterCallContext, request: ChatRequest) -> dict[str, Any]:
    system_texts: list[str] = []
    contents: list[dict[str, Any]] = []
    include_sig = ctx.capabilities.supports_thought_signature

    for msg in request.messages:
        if msg.role == "system":
            if msg.content:
                system_texts.append(msg.content)
            continue
        if msg.role == "assistant":
            parts = _build_assistant_parts(msg, include_thought_signature=include_sig)
            if parts:
                contents.append({"role": "model", "parts": parts})
            continue
        role_name, parts = _build_user_or_tool_parts(msg)
        if parts:
            contents.append({"role": role_name, "parts": parts})

    payload: dict[str, Any] = {
        "contents": contents,
        "generationConfig": _build_generation_config(ctx, request),
    }
    if system_texts:
        payload["systemInstruction"] = {"parts": [{"text": "\n\n".join(system_texts)}]}
    if request.tools and ctx.capabilities.supports_tools:
        payload["tools"] = [
            {
                "functionDeclarations": [
                    {
                        "name": tool.name,
                        "description": tool.description,
                        "parameters": tool.parameters_schema,
                    }
                    for tool in request.tools
                ]
            }
        ]
    return payload


def _parse_usage(data: dict[str, Any]) -> TokenUsage:
    meta = data.get("usageMetadata")
    if not isinstance(meta, dict):
        return TokenUsage()
    prompt = int(meta.get("promptTokenCount") or 0)
    candidates = int(meta.get("candidatesTokenCount") or 0)
    thoughts = int(meta.get("thoughtsTokenCount") or 0)
    return TokenUsage(input_tokens=max(0, prompt), output_tokens=max(0, candidates + thoughts))


def _parse_parts(
    parts: list[Any],
    *,
    capture_signature: bool,
) -> tuple[list[str], list[ToolCall], str | None]:
    texts: list[str] = []
    tool_calls: list[ToolCall] = []
    thought_sig: str | None = None

    for idx, part in enumerate(parts):
        if not isinstance(part, dict):
            continue
        raw_sig = part.get("thoughtSignature")
        sig = raw_sig if (capture_signature and isinstance(raw_sig, str) and raw_sig) else None
        if sig and thought_sig is None:
            thought_sig = sig
        text = part.get("text")
        if isinstance(text, str):
            texts.append(text)
        fc = part.get("functionCall")
        if isinstance(fc, dict):
            name = fc.get("name")
            args = fc.get("args")
            if isinstance(name, str) and name:
                tool_calls.append(
                    ToolCall(
                        id=str(fc.get("id") or f"call_{idx}"),
                        name=name,
                        arguments=args if isinstance(args, dict) else {},
                        thought_signature=sig,
                    )
                )
    return texts, tool_calls, thought_sig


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


def _embedding_task_type(input_type: str) -> str:
    return "RETRIEVAL_QUERY" if input_type == "query" else "RETRIEVAL_DOCUMENT"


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


class GeminiAdapter(ChatAdapter, EmbeddingAdapter):
    """Config-driven Gemini API adapter (header auth, thinking modes, thought_signature, MRL)."""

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
        url = f"{base_url}/models/{ctx.model_id}:generateContent"
        headers = build_auth_headers(ctx.provider, api_key)
        payload = _build_chat_payload(ctx, request)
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
        candidates = data.get("candidates")
        if not isinstance(candidates, list) or not candidates:
            raise ProviderCallError(
                provider_id=ctx.provider.id,
                model_id=ctx.model_id,
                reason_code="invalid_response",
                message="Provider returned no candidates.",
                retryable=True,
                triggers_cooldown=False,
            )
        first = candidates[0] if isinstance(candidates[0], dict) else {}
        raw_content = first.get("content")
        content = raw_content if isinstance(raw_content, dict) else {}
        parts_val = content.get("parts")
        raw_parts = parts_val if isinstance(parts_val, list) else []
        texts, tool_calls, thought_sig = _parse_parts(
            raw_parts, capture_signature=ctx.capabilities.supports_thought_signature
        )
        full_text = "".join(texts)
        finish_reason = (
            str(first["finishReason"]) if first.get("finishReason") is not None else None
        )
        return ChatResponse(
            text=full_text,
            provider_id=ctx.provider.id,
            model_id=ctx.model_id,
            usage=_parse_usage(data),
            finish_reason=finish_reason,
            tool_calls=tuple(tool_calls),
            thought_signature=thought_sig,
            parsed_json=_parse_json_output(full_text, request),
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
        url = f"{base_url}/models/{ctx.model_id}:streamGenerateContent?alt=sse"
        headers = build_auth_headers(ctx.provider, api_key)
        payload = _build_chat_payload(ctx, request)
        capture_sig = ctx.capabilities.supports_thought_signature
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
                        if "usageMetadata" in event_obj:
                            last_usage = _parse_usage(event_obj)
                        candidates = event_obj.get("candidates")
                        if not isinstance(candidates, list) or not candidates:
                            continue
                        first = candidates[0] if isinstance(candidates[0], dict) else {}
                        if first.get("finishReason") is not None:
                            last_finish = str(first["finishReason"])
                        raw_content = first.get("content")
                        content = raw_content if isinstance(raw_content, dict) else {}
                        parts_val = content.get("parts")
                        parts = parts_val if isinstance(parts_val, list) else []
                        texts, tool_calls, thought_sig = _parse_parts(
                            parts, capture_signature=capture_sig
                        )
                        delta_text = "".join(texts)
                        if delta_text or tool_calls or thought_sig:
                            yield StreamChunk(
                                delta_text=delta_text,
                                thought_signature=thought_sig,
                                tool_call_delta=tool_calls[0] if tool_calls else None,
                                finish_reason=last_finish,
                                usage=last_usage,
                            )
            except (httpx.TimeoutException, httpx.HTTPError) as exc:
                raise _transport_error(
                    exc, provider_id=ctx.provider.id, model_id=ctx.model_id
                ) from exc

        yield StreamChunk(finish_reason=last_finish, usage=last_usage, is_final=True)

    async def _embed_batch(  # noqa: PLR0913 — explicit per-batch HTTP invocation
        self,
        client: httpx.AsyncClient,
        *,
        base_url: str,
        ctx: AdapterCallContext,
        headers: dict[str, str],
        texts: list[str],
        request: EmbeddingRequest,
    ) -> list[list[float]]:
        profile = request.profile
        task_type = _embedding_task_type(request.input_type)
        if len(texts) == 1:
            url = f"{base_url}/models/{ctx.model_id}:embedContent"
            single_body: dict[str, Any] = {
                "content": {"parts": [{"text": texts[0]}]},
                "taskType": task_type,
            }
            if profile.mrl_truncate_to is not None:
                single_body["outputDimensionality"] = profile.mrl_truncate_to
            response = await client.post(url, headers=headers, json=single_body)
            ensure_ok_response(response, provider_id=ctx.provider.id, model_id=ctx.model_id)
            data = parse_json_response(response, provider_id=ctx.provider.id, model_id=ctx.model_id)
            emb = data.get("embedding")
            values = emb.get("values") if isinstance(emb, dict) else None
            if not isinstance(values, list):
                raise ProviderCallError(
                    provider_id=ctx.provider.id,
                    model_id=ctx.model_id,
                    reason_code="invalid_response",
                    message="Embedding response missing 'embedding.values'.",
                    retryable=True,
                    triggers_cooldown=False,
                )
            return [
                truncate_and_normalize_vector(
                    values,
                    native_dims=profile.native_dims,
                    target_dims=profile.indexed_dims,
                    mrl_truncate_to=profile.mrl_truncate_to,
                    normalization_mode=profile.normalization_mode,
                    provider_id=ctx.provider.id,
                    model_id=ctx.model_id,
                )
            ]

        url = f"{base_url}/models/{ctx.model_id}:batchEmbedContents"
        requests_list: list[dict[str, Any]] = []
        for text in texts:
            item: dict[str, Any] = {
                "model": f"models/{ctx.model_id}",
                "content": {"parts": [{"text": text}]},
                "taskType": task_type,
            }
            if profile.mrl_truncate_to is not None:
                item["outputDimensionality"] = profile.mrl_truncate_to
            requests_list.append(item)

        response = await client.post(url, headers=headers, json={"requests": requests_list})
        ensure_ok_response(response, provider_id=ctx.provider.id, model_id=ctx.model_id)
        data = parse_json_response(response, provider_id=ctx.provider.id, model_id=ctx.model_id)
        raw_embeddings = data.get("embeddings")
        if not isinstance(raw_embeddings, list) or len(raw_embeddings) != len(texts):
            raise ProviderCallError(
                provider_id=ctx.provider.id,
                model_id=ctx.model_id,
                reason_code="invalid_response",
                message="Batch embedding response count did not match input batch.",
                retryable=True,
                triggers_cooldown=False,
            )
        vectors: list[list[float]] = []
        for emb in raw_embeddings:
            values = emb.get("values") if isinstance(emb, dict) else None
            if not isinstance(values, list):
                raise ProviderCallError(
                    provider_id=ctx.provider.id,
                    model_id=ctx.model_id,
                    reason_code="invalid_response",
                    message="Batch embedding entry missing 'values'.",
                    retryable=True,
                    triggers_cooldown=False,
                )
            vectors.append(
                truncate_and_normalize_vector(
                    values,
                    native_dims=profile.native_dims,
                    target_dims=profile.indexed_dims,
                    mrl_truncate_to=profile.mrl_truncate_to,
                    normalization_mode=profile.normalization_mode,
                    provider_id=ctx.provider.id,
                    model_id=ctx.model_id,
                )
            )
        return vectors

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
        headers = build_auth_headers(ctx.provider, api_key)
        batches = batch_items(request.texts, request.profile.batch_size)
        start = time.perf_counter()
        all_vectors: list[list[float]] = []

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
                        vectors = await self._embed_batch(
                            client,
                            base_url=base_url,
                            ctx=ctx,
                            headers=headers,
                            texts=batch,
                            request=request,
                        )
                        all_vectors.extend(vectors)
            except (httpx.TimeoutException, httpx.HTTPError) as exc:
                raise _transport_error(
                    exc, provider_id=ctx.provider.id, model_id=ctx.model_id
                ) from exc

        return EmbeddingResponse(
            vectors=all_vectors,
            dimensions=request.profile.indexed_dims,
            provider_id=ctx.provider.id,
            model_id=ctx.model_id,
            space_key=request.profile.space_key,
            usage=TokenUsage(),
            latency_ms=elapsed_ms(start),
        )
