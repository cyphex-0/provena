from __future__ import annotations

import asyncio
import math
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

import httpx
import structlog

from provena.core.errors import AllProvidersRateLimitedError, SSRFBlockedError
from provena.providers.adapters.base import ProviderCallError, RerankRequest
from provena.retrieval.hybrid import (
    HybridSearchConfig,
    RetrievalFilters,
    RetrievedChunk,
    hybrid_search_candidates,
)

if TYPE_CHECKING:
    from collections.abc import Sequence
    from decimal import Decimal
    from uuid import UUID

    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from provena.auth.service import Principal
    from provena.core.config import Settings
    from provena.providers.catalog import CatalogService
    from provena.providers.router import FailoverCallback, ModelRouter

logger = structlog.get_logger("provena.retrieval.fusion")

_RANK_INF = 10**9


def _validate_weight(value: float, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        msg = f"{name} must be a non-negative finite number."
        raise ValueError(msg)  # noqa: TRY004 — explicit public ValueError contract
    num = float(value)
    if not math.isfinite(num) or num < 0.0:
        msg = f"{name} must be a non-negative finite number."
        raise ValueError(msg)
    return num


def _validate_positive_int(value: int, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        msg = f"{name} must be a positive integer."
        raise ValueError(msg)
    return value


@dataclass(frozen=True)
class FusionConfig:
    """Weighted RRF, Multi-Document Diversity Rule, and optional 2nd-stage reranker config."""

    rrf_k: int = 60
    semantic_weight: float = 1.0
    fts_weight: float = 1.0
    exact_code_weight: float = 1.5
    max_per_document: int = 2
    rerank_enabled: bool = True
    rerank_pool_size: int = 20

    def __post_init__(self) -> None:
        _validate_positive_int(self.rrf_k, "rrf_k")
        _validate_weight(self.semantic_weight, "semantic_weight")
        _validate_weight(self.fts_weight, "fts_weight")
        _validate_weight(self.exact_code_weight, "exact_code_weight")
        _validate_positive_int(self.max_per_document, "max_per_document")
        _validate_positive_int(self.rerank_pool_size, "rerank_pool_size")

    @classmethod
    def from_settings(cls, settings: Settings) -> FusionConfig:
        return cls(
            rrf_k=settings.RETRIEVAL_RRF_K,
            semantic_weight=settings.RETRIEVAL_WEIGHT_SEMANTIC,
            fts_weight=settings.RETRIEVAL_WEIGHT_FTS,
            exact_code_weight=settings.RETRIEVAL_WEIGHT_EXACT_CODE,
            max_per_document=settings.RETRIEVAL_DIVERSITY_MAX_PER_DOC,
        )


@dataclass(frozen=True)
class FusionResult:
    """Final fused, diversity-balanced, and optionally reranked retrieval output."""

    chunks: tuple[RetrievedChunk, ...]
    rrf_ranked_count: int
    distinct_doc_count: int
    diversity_relaxed: bool
    rerank_used: bool = False
    rerank_degraded: bool = False
    rerank_provider_id: str | None = None
    rerank_model_id: str | None = None
    rerank_latency_ms: int = 0
    rerank_cost_usd: Decimal | None = None


def weighted_rrf_fuse(
    candidates: Sequence[RetrievedChunk],
    *,
    config: FusionConfig,
) -> list[RetrievedChunk]:
    """Combine semantic, FTS, and exact-code ranks with deterministic tie-breaking."""
    if not candidates:
        return []
    k = config.rrf_k
    scored: list[RetrievedChunk] = []
    for chunk in candidates:
        score = 0.0
        if chunk.semantic_rank is not None:
            score += config.semantic_weight / (k + chunk.semantic_rank)
        if chunk.fts_rank is not None:
            score += config.fts_weight / (k + chunk.fts_rank)
        if chunk.exact_rank is not None:
            score += config.exact_code_weight / (k + chunk.exact_rank)
        scored.append(replace(chunk, rrf_score=score, final_score=score, selected_via="hybrid"))

    scored.sort(
        key=lambda c: (
            -c.rrf_score,
            -len(c.exact_code_matches),
            c.semantic_rank if c.semantic_rank is not None else _RANK_INF,
            c.fts_rank if c.fts_rank is not None else _RANK_INF,
            c.exact_rank if c.exact_rank is not None else _RANK_INF,
            str(c.chunk_id),
        )
    )
    return scored


def apply_multi_doc_diversity(
    ranked: Sequence[RetrievedChunk],
    *,
    top_k: int,
    max_per_document: int,
) -> tuple[list[RetrievedChunk], bool]:
    """Enforce per-document slot cap; relax gracefully only when fewer eligible docs exist."""
    if isinstance(top_k, bool) or not isinstance(top_k, int) or top_k < 0:
        msg = "top_k must be a non-negative integer."
        raise ValueError(msg)
    _validate_positive_int(max_per_document, "max_per_document")
    if top_k == 0 or not ranked:
        return [], False

    selected: list[RetrievedChunk] = []
    overflow: list[RetrievedChunk] = []
    doc_counts: dict[UUID, int] = {}

    for chunk in ranked:
        if len(selected) >= top_k:
            break
        current = doc_counts.get(chunk.document_id, 0)
        if current < max_per_document:
            selected.append(chunk)
            doc_counts[chunk.document_id] = current + 1
        else:
            overflow.append(chunk)

    relaxed = False
    if len(selected) < top_k and overflow:
        relaxed = True
        for chunk in overflow:
            if len(selected) >= top_k:
                break
            selected.append(chunk)

    return selected, relaxed


def _format_rerank_document(chunk: RetrievedChunk) -> str:
    section = chunk.section_heading or f"p.{chunk.primary_page}"
    return f"[{chunk.document_filename} | {section}]\n{chunk.content}"


def _apply_validated_rerank_order(
    pool: Sequence[RetrievedChunk],
    results: Sequence[tuple[int, float]],
) -> list[RetrievedChunk] | None:
    """Validate rerank indices/scores strictly; return None on any invalid payload."""
    if not results:
        return None
    seen: set[int] = set()
    scored_entries: list[tuple[float, int, RetrievedChunk]] = []
    for idx, raw_score in results:
        if isinstance(idx, bool) or not isinstance(idx, int) or not (0 <= idx < len(pool)):
            return None
        if idx in seen:
            return None
        if isinstance(raw_score, bool) or not isinstance(raw_score, (int, float)):
            return None
        score = float(raw_score)
        if not math.isfinite(score):
            return None
        seen.add(idx)
        scored_entries.append((score, idx, pool[idx]))

    scored_entries.sort(key=lambda item: (-item[0], item[1]))
    reordered = [
        replace(chunk, rerank_score=score, final_score=score, selected_via="reranked")
        for score, _, chunk in scored_entries
    ]
    for orig_idx, chunk in enumerate(pool):
        if orig_idx not in seen:
            reordered.append(chunk)
    return reordered


async def fuse_and_rerank(  # noqa: PLR0913
    query: str,
    candidates: Sequence[RetrievedChunk],
    *,
    top_k: int,
    config: FusionConfig,
    model_router: ModelRouter | None = None,
    principal: Principal | None = None,
    workspace_id: UUID | None = None,
    on_failover: FailoverCallback | None = None,
    strict_byok_only: bool = False,
) -> FusionResult:
    """Fuse ranks via weighted RRF, select diversity-aware rerank pool, optionally rerank."""
    fused = weighted_rrf_fuse(candidates, config=config)
    if not fused or top_k <= 0:
        return FusionResult(
            chunks=(),
            rrf_ranked_count=len(fused),
            distinct_doc_count=0,
            diversity_relaxed=False,
        )

    rerank_target = max(top_k, min(len(fused), config.rerank_pool_size))
    rerank_pool, _ = apply_multi_doc_diversity(
        fused,
        top_k=rerank_target,
        max_per_document=config.max_per_document,
    )

    ordered_pool: list[RetrievedChunk] = list(rerank_pool)
    rerank_used = False
    rerank_degraded = False
    rerank_provider_id: str | None = None
    rerank_model_id: str | None = None
    rerank_latency_ms = 0
    rerank_cost_usd: Decimal | None = None

    if config.rerank_enabled and model_router is not None and len(rerank_pool) > 1:
        docs_payload = tuple(_format_rerank_document(c) for c in rerank_pool)
        try:
            rerank_req = RerankRequest(query=query, documents=docs_payload, top_n=len(rerank_pool))
            if strict_byok_only:
                response = await model_router.rerank(
                    rerank_req,
                    principal=principal,
                    workspace_id=workspace_id,
                    on_failover=on_failover,
                    strict_byok_only=True,
                )
            else:
                response = await model_router.rerank(
                    rerank_req,
                    principal=principal,
                    workspace_id=workspace_id,
                    on_failover=on_failover,
                )
        except (SSRFBlockedError, asyncio.CancelledError):
            raise
        except (
            AllProvidersRateLimitedError,
            ProviderCallError,
            TimeoutError,
            httpx.TimeoutException,
        ) as exc:
            logger.warning(
                "rerank_degraded_to_rrf",
                workspace_id=str(workspace_id) if workspace_id else None,
                error_type=type(exc).__name__,
            )
            rerank_degraded = True
        else:
            if response.unavailable:
                rerank_degraded = True
            else:
                reordered = _apply_validated_rerank_order(
                    rerank_pool,
                    [(item.index, item.relevance_score) for item in response.results],
                )
                if reordered is None:
                    logger.warning(
                        "rerank_invalid_indices_degraded_to_rrf",
                        workspace_id=str(workspace_id) if workspace_id else None,
                        provider_id=response.provider_id,
                    )
                    rerank_degraded = True
                else:
                    ordered_pool = reordered
                    rerank_used = True
                    rerank_provider_id = response.provider_id
                    rerank_model_id = response.model_id
                    rerank_latency_ms = response.latency_ms
                    rerank_cost_usd = response.estimated_cost_usd

    final_chunks, relaxed = apply_multi_doc_diversity(
        ordered_pool,
        top_k=top_k,
        max_per_document=config.max_per_document,
    )
    return FusionResult(
        chunks=tuple(final_chunks),
        rrf_ranked_count=len(fused),
        distinct_doc_count=len({c.document_id for c in final_chunks}),
        diversity_relaxed=relaxed,
        rerank_used=rerank_used,
        rerank_degraded=rerank_degraded,
        rerank_provider_id=rerank_provider_id,
        rerank_model_id=rerank_model_id,
        rerank_latency_ms=rerank_latency_ms,
        rerank_cost_usd=rerank_cost_usd,
    )


async def hybrid_search(  # noqa: PLR0913
    session_factory: async_sessionmaker[AsyncSession],
    query: str,
    *,
    workspace_id: UUID,
    top_k: int,
    settings: Settings,
    catalog: CatalogService,
    model_router: ModelRouter,
    principal: Principal | None = None,
    filters: RetrievalFilters | None = None,
    hybrid_config: HybridSearchConfig | None = None,
    fusion_config: FusionConfig | None = None,
    embedding_profile_id: UUID | None = None,
    query_embedding: Sequence[float] | None = None,
    on_failover: FailoverCallback | None = None,
) -> FusionResult:
    """Convenience orchestrator executing hybrid retrieval + weighted RRF + diversity + rerank."""
    cand_result = await hybrid_search_candidates(
        session_factory,
        query,
        workspace_id=workspace_id,
        settings=settings,
        catalog=catalog,
        model_router=model_router,
        principal=principal,
        filters=filters,
        hybrid_config=hybrid_config,
        embedding_profile_id=embedding_profile_id,
        query_embedding=query_embedding,
        on_failover=on_failover,
    )
    cfg = fusion_config if fusion_config is not None else FusionConfig.from_settings(settings)
    return await fuse_and_rerank(
        query,
        cand_result.candidates,
        top_k=top_k,
        config=cfg,
        model_router=model_router,
        principal=principal,
        workspace_id=workspace_id,
        on_failover=on_failover,
    )
