from __future__ import annotations

import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, ConfigDict

from provena.agent._structured import (
    elapsed_ms,
    escape_untrusted_text,
    parse_structured_payload,
)
from provena.core.normalization import to_nfc
from provena.providers.adapters.base import ChatMessage, ChatRequest, TokenUsage

if TYPE_CHECKING:
    from decimal import Decimal
    from uuid import UUID

    from provena.agent.classifier import QueryClass
    from provena.auth.service import Principal
    from provena.providers.router import FailoverCallback, ModelRouter

DEFAULT_MAX_SUB_QUERIES = 4
DEMO_MAX_SUB_QUERIES = 3
_DECOMPOSE_MAX_OUTPUT_TOKENS = 256

DECOMPOSE_SYSTEM_PROMPT = (
    "You are Provena's query planner. Break compound comparison or multi-document "
    "questions into short, focused, independent search sub-queries.\n"
    "Rules:\n"
    "- Emit at most the requested number of sub-queries.\n"
    "- Keep exact alphanumeric codes (e.g., BRPD-14, ERR_409_IDEMPOTENCY) and Bengali "
    "terms verbatim.\n"
    "- Do not answer the question or invent facts.\n"
    "- Return ONLY valid JSON matching the requested schema."
)

DECOMPOSE_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["sub_queries"],
    "properties": {
        "sub_queries": {
            "type": "array",
            "items": {"type": "string"},
        },
    },
}


class _DecomposePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sub_queries: list[str]


@dataclass(frozen=True)
class DecompositionResult:
    """Bounded sub-query decomposition result."""

    sub_queries: tuple[str, ...]
    decomposed: bool
    usage: TokenUsage
    estimated_cost_usd: Decimal | None
    latency_ms: int
    used_fallback: bool = False


def should_decompose(query_class: QueryClass) -> bool:
    """Return True when query class benefits from compound sub-query decomposition."""
    return query_class in {"multi_part_comparison", "multi_doc_cross_check"}


def _dedupe_sub_queries(items: list[str], *, limit: int) -> tuple[str, ...]:
    seen: set[str] = set()
    out: list[str] = []
    for raw in items:
        cleaned = to_nfc(raw).strip()
        if not cleaned:
            continue
        key = cleaned.casefold()
        if key in seen:
            continue
        seen.add(key)
        out.append(cleaned)
        if len(out) >= limit:
            break
    return tuple(out)


async def decompose_query(  # noqa: PLR0913
    query: str,
    query_class: QueryClass,
    *,
    max_sub_queries: int = DEFAULT_MAX_SUB_QUERIES,
    model_router: ModelRouter,
    principal: Principal | None = None,
    workspace_id: UUID | None = None,
    on_failover: FailoverCallback | None = None,
    strict_byok_only: bool = False,
) -> DecompositionResult:
    """Split a compound query into bounded focused sub-queries via fast_router."""
    clean_query = to_nfc(query).strip()
    cap = max(1, min(int(max_sub_queries), DEFAULT_MAX_SUB_QUERIES))
    if not should_decompose(query_class):
        return DecompositionResult(
            sub_queries=(clean_query,),
            decomposed=False,
            usage=TokenUsage(),
            estimated_cost_usd=None,
            latency_ms=0,
        )

    user_content = (
        f"Query class: {query_class}\n"
        f"Maximum sub-queries: {cap}\n"
        f"Question:\n{escape_untrusted_text(clean_query)}"
    )
    t0 = time.perf_counter()
    chat_req = ChatRequest(
        messages=(
            ChatMessage(role="system", content=DECOMPOSE_SYSTEM_PROMPT),
            ChatMessage(role="user", content=user_content),
        ),
        temperature=0.0,
        max_output_tokens=_DECOMPOSE_MAX_OUTPUT_TOKENS,
        response_format_json_schema=DECOMPOSE_JSON_SCHEMA,
        require_structured_output=True,
    )
    if strict_byok_only:
        response = await model_router.chat(
            chat_req,
            role="fast_router",
            principal=principal,
            workspace_id=workspace_id,
            on_failover=on_failover,
            strict_byok_only=True,
        )
    else:
        response = await model_router.chat(
            chat_req,
            role="fast_router",
            principal=principal,
            workspace_id=workspace_id,
            on_failover=on_failover,
        )
    duration_ms = elapsed_ms(t0)

    parsed = parse_structured_payload(response, _DecomposePayload)
    if parsed is None:
        return DecompositionResult(
            sub_queries=(clean_query,),
            decomposed=False,
            usage=response.usage,
            estimated_cost_usd=response.estimated_cost_usd,
            latency_ms=duration_ms,
            used_fallback=True,
        )

    deduped = _dedupe_sub_queries(parsed.sub_queries, limit=cap)
    if not deduped:
        return DecompositionResult(
            sub_queries=(clean_query,),
            decomposed=False,
            usage=response.usage,
            estimated_cost_usd=response.estimated_cost_usd,
            latency_ms=duration_ms,
            used_fallback=True,
        )

    return DecompositionResult(
        sub_queries=deduped,
        decomposed=True,
        usage=response.usage,
        estimated_cost_usd=response.estimated_cost_usd,
        latency_ms=duration_ms,
        used_fallback=False,
    )
