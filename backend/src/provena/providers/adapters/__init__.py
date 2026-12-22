from __future__ import annotations

from typing import TYPE_CHECKING, Any

from provena.providers.adapters.anthropic import AnthropicAdapter
from provena.providers.adapters.base import (
    FAILOVER_REASON_CODES,
    AdapterCallContext,
    AdapterCapabilities,
    ChatAdapter,
    ChatMessage,
    ChatRequest,
    ChatResponse,
    EmbeddingAdapter,
    EmbeddingRequest,
    EmbeddingResponse,
    FailoverEvent,
    FailoverReasonCode,
    ImagePart,
    ProviderCallError,
    RerankAdapter,
    RerankItem,
    RerankRequest,
    RerankResponse,
    StreamChunk,
    TokenUsage,
    ToolCall,
    ToolDefinition,
)
from provena.providers.adapters.cloudflare_embed import CloudflareEmbedAdapter
from provena.providers.adapters.gemini import GeminiAdapter
from provena.providers.adapters.jina_cohere import CohereRerankAdapter, JinaAdapter
from provena.providers.adapters.openai_compat import OpenAICompatAdapter

if TYPE_CHECKING:
    from provena.core.config import Settings

__all__ = [
    "FAILOVER_REASON_CODES",
    "AdapterCallContext",
    "AdapterCapabilities",
    "AnthropicAdapter",
    "ChatAdapter",
    "ChatMessage",
    "ChatRequest",
    "ChatResponse",
    "CloudflareEmbedAdapter",
    "CohereRerankAdapter",
    "EmbeddingAdapter",
    "EmbeddingRequest",
    "EmbeddingResponse",
    "FailoverEvent",
    "FailoverReasonCode",
    "GeminiAdapter",
    "ImagePart",
    "JinaAdapter",
    "OpenAICompatAdapter",
    "ProviderCallError",
    "RerankAdapter",
    "RerankItem",
    "RerankRequest",
    "RerankResponse",
    "StreamChunk",
    "TokenUsage",
    "ToolCall",
    "ToolDefinition",
    "build_default_adapter_registry",
]


def build_default_adapter_registry(settings: Settings) -> dict[str, Any]:
    """Build adapter registry keyed purely by catalog `adapter_kind`."""
    return {
        "gemini": GeminiAdapter(settings),
        "openai_compat": OpenAICompatAdapter(settings),
        "anthropic": AnthropicAdapter(settings),
        "cloudflare_embed": CloudflareEmbedAdapter(settings),
        "jina": JinaAdapter(settings),
        "cohere": CohereRerankAdapter(settings),
    }
