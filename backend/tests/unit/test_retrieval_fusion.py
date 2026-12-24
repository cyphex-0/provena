from __future__ import annotations

import asyncio
from decimal import Decimal
from uuid import UUID, uuid4

import httpx
import pytest

from provena.core.errors import AllProvidersRateLimitedError, SSRFBlockedError
from provena.providers.adapters.base import (
    ProviderCallError,
    RerankItem,
    RerankRequest,
    RerankResponse,
    TokenUsage,
)
from provena.retrieval.fusion import (
    FusionConfig,
    apply_multi_doc_diversity,
    fuse_and_rerank,
    weighted_rrf_fuse,
)
from provena.retrieval.hybrid import (
    HybridSearchConfig,
    RetrievalFilters,
    RetrievedChunk,
    count_exact_code_matches,
    escape_like_pattern,
    extract_exact_lookup_tokens,
)

pytestmark = pytest.mark.unit


def _make_chunk(  # noqa: PLR0913 — compact test chunk builder
    *,
    chunk_id: UUID | None = None,
    document_id: UUID | None = None,
    filename: str = "policy.pdf",
    primary_page: int = 1,
    section_heading: str | None = "Overview",
    content: str = "Standard SME loan guideline.",
    semantic_rank: int | None = None,
    fts_rank: int | None = None,
    exact_rank: int | None = None,
    exact_code_matches: tuple[str, ...] = (),
    low_ocr_confidence: bool = False,
) -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=chunk_id or uuid4(),
        document_id=document_id or uuid4(),
        document_filename=filename,
        document_date=None,
        document_year=2025,
        doc_type="digital",
        chunk_index=0,
        primary_page=primary_page,
        page_numbers=(primary_page,),
        table_group_id=None,
        section_heading=section_heading,
        content=content,
        low_ocr_confidence=low_ocr_confidence,
        tags=("sme",),
        semantic_distance=0.1 if semantic_rank is not None else None,
        semantic_rank=semantic_rank,
        fts_score=0.8 if fts_rank is not None else None,
        fts_rank=fts_rank,
        exact_score=1.0 if exact_rank is not None else None,
        exact_rank=exact_rank,
        exact_code_matches=exact_code_matches,
    )


class _StubRerankRouter:
    def __init__(
        self,
        response: RerankResponse | None = None,
        exc: BaseException | None = None,
    ) -> None:
        self._response = response
        self._exc = exc
        self.calls: list[RerankRequest] = []

    async def rerank(
        self,
        request: RerankRequest,
        *,
        principal: object = None,  # noqa: ARG002
        workspace_id: UUID | None = None,  # noqa: ARG002
        override: object = None,  # noqa: ARG002
        on_failover: object = None,  # noqa: ARG002
    ) -> RerankResponse:
        self.calls.append(request)
        if self._exc is not None:
            raise self._exc
        assert self._response is not None
        return self._response


def test_weighted_rrf_exact_code_beats_semantic_rank_one() -> None:
    unrelated = _make_chunk(filename="unrelated.pdf", semantic_rank=1)
    exact_hit = _make_chunk(
        filename="circular.pdf",
        content="Per BRPD-14 the ceiling is revised.",
        exact_rank=1,
        exact_code_matches=("BRPD-14",),
    )
    cfg = FusionConfig(rrf_k=60, semantic_weight=1.0, fts_weight=1.0, exact_code_weight=1.5)

    ranked = weighted_rrf_fuse([unrelated, exact_hit], config=cfg)

    assert [c.chunk_id for c in ranked] == [exact_hit.chunk_id, unrelated.chunk_id]
    assert ranked[0].rrf_score == pytest.approx(1.5 / 61.0)
    assert ranked[1].rrf_score == pytest.approx(1.0 / 61.0)
    assert ranked[0].final_score == ranked[0].rrf_score


def test_weighted_rrf_tie_break_is_deterministic() -> None:
    id_a = UUID("00000000-0000-0000-0000-00000000000a")
    id_b = UUID("00000000-0000-0000-0000-00000000000b")
    c_b = _make_chunk(chunk_id=id_b, semantic_rank=1)
    c_a = _make_chunk(chunk_id=id_a, semantic_rank=1)
    cfg = FusionConfig()

    ranked_1 = weighted_rrf_fuse([c_b, c_a], config=cfg)
    ranked_2 = weighted_rrf_fuse([c_a, c_b], config=cfg)

    assert [c.chunk_id for c in ranked_1] == [id_a, id_b]
    assert [c.chunk_id for c in ranked_2] == [id_a, id_b]


def test_multi_doc_diversity_guarantees_amendment_and_relaxes_gracefully() -> None:
    big_doc_id = uuid4()
    amend_doc_id = uuid4()
    big_chunks = [
        _make_chunk(document_id=big_doc_id, filename="manual_200p.pdf", semantic_rank=i + 1)
        for i in range(200)
    ]
    amend_chunks = [
        _make_chunk(document_id=amend_doc_id, filename="amendment_2p.pdf", semantic_rank=201),
        _make_chunk(document_id=amend_doc_id, filename="amendment_2p.pdf", semantic_rank=202),
    ]
    all_chunks = [*big_chunks, *amend_chunks]

    selected, relaxed = apply_multi_doc_diversity(all_chunks, top_k=6, max_per_document=2)

    assert len(selected) == 6
    assert relaxed is True
    amend_in_selected = [c for c in selected if c.document_id == amend_doc_id]
    assert len(amend_in_selected) == 2
    assert {c.chunk_id for c in amend_in_selected} == {c.chunk_id for c in amend_chunks}


def test_multi_doc_diversity_strict_cap_does_not_relax_when_enough_docs() -> None:
    docs = [uuid4() for _ in range(4)]
    ranked = [
        _make_chunk(document_id=docs[0], semantic_rank=1),
        _make_chunk(document_id=docs[0], semantic_rank=2),
        _make_chunk(document_id=docs[0], semantic_rank=3),
        _make_chunk(document_id=docs[1], semantic_rank=4),
        _make_chunk(document_id=docs[2], semantic_rank=5),
        _make_chunk(document_id=docs[3], semantic_rank=6),
    ]

    selected, relaxed = apply_multi_doc_diversity(ranked, top_k=5, max_per_document=2)

    assert len(selected) == 5
    assert relaxed is False
    assert sum(1 for c in selected if c.document_id == docs[0]) == 2
    assert len({c.document_id for c in selected}) == 4


async def test_fuse_and_rerank_uses_diversity_pool_and_reorders_cleanly() -> None:
    big_doc_id = uuid4()
    amend_doc_id = uuid4()
    big_chunks = [
        _make_chunk(
            document_id=big_doc_id,
            filename="manual.pdf",
            content=f"Manual chunk {i}",
            semantic_rank=i + 1,
        )
        for i in range(25)
    ]
    amend = _make_chunk(
        document_id=amend_doc_id,
        filename="amendment.pdf",
        content="Updated interest cap is 9.25%.",
        semantic_rank=26,
    )
    # Place amendment at index 5 in a 6-item rerank pool after diversity, and score it highest.
    router = _StubRerankRouter(
        response=RerankResponse(
            results=[
                RerankItem(index=2, relevance_score=0.99),
                RerankItem(index=0, relevance_score=0.40),
            ],
            provider_id="jina",
            model_id="test-reranker",
            usage=TokenUsage(input_tokens=120, output_tokens=0),
            latency_ms=33,
            estimated_cost_usd=Decimal("0.000000"),
            unavailable=False,
        )
    )
    cfg = FusionConfig(max_per_document=2, rerank_enabled=True, rerank_pool_size=6)

    result = await fuse_and_rerank(
        "interest cap",
        [*big_chunks, amend],
        top_k=4,
        config=cfg,
        model_router=router,  # type: ignore[arg-type]
    )

    assert len(router.calls) == 1
    assert any("amendment.pdf" in doc for doc in router.calls[0].documents)
    assert result.rerank_used is True
    assert result.rerank_degraded is False
    assert result.rerank_provider_id == "jina"
    assert result.rerank_latency_ms == 33
    assert result.chunks[0].document_id == amend_doc_id
    assert result.chunks[0].rerank_score == pytest.approx(0.99)
    assert result.chunks[0].selected_via == "reranked"


@pytest.mark.parametrize(
    "router",
    [
        _StubRerankRouter(
            response=RerankResponse(results=[], provider_id=None, model_id=None, unavailable=True)
        ),
        _StubRerankRouter(exc=TimeoutError("rerank timed out")),
        _StubRerankRouter(exc=httpx.ReadTimeout("timeout")),
        _StubRerankRouter(exc=AllProvidersRateLimitedError(retry_after_seconds=30)),
        _StubRerankRouter(
            exc=ProviderCallError(
                provider_id="cohere",
                model_id="test-rerank",
                reason_code="rate_limited",
                message="429",
                status_code=429,
            )
        ),
        _StubRerankRouter(
            response=RerankResponse(
                results=[RerankItem(index=99, relevance_score=0.9)],
                provider_id="jina",
                model_id="bad-idx",
            )
        ),
        _StubRerankRouter(
            response=RerankResponse(
                results=[
                    RerankItem(index=0, relevance_score=0.9),
                    RerankItem(index=0, relevance_score=0.8),
                ],
                provider_id="jina",
                model_id="dup-idx",
            )
        ),
    ],
)
async def test_fuse_and_rerank_degrades_deterministically_to_rrf_order(
    router: _StubRerankRouter,
) -> None:
    c1 = _make_chunk(filename="doc1.pdf", exact_rank=1, exact_code_matches=("BRPD-14",))
    c2 = _make_chunk(filename="doc2.pdf", semantic_rank=1)
    c3 = _make_chunk(filename="doc3.pdf", semantic_rank=2)
    cfg = FusionConfig(max_per_document=2, rerank_enabled=True, rerank_pool_size=10)

    baseline = await fuse_and_rerank("BRPD-14", [c3, c2, c1], top_k=3, config=cfg)
    degraded = await fuse_and_rerank(
        "BRPD-14",
        [c3, c2, c1],
        top_k=3,
        config=cfg,
        model_router=router,  # type: ignore[arg-type]
    )

    assert [c.chunk_id for c in degraded.chunks] == [c.chunk_id for c in baseline.chunks]
    assert degraded.rerank_used is False
    assert degraded.rerank_degraded is True


@pytest.mark.parametrize("exc", [asyncio.CancelledError(), SSRFBlockedError()])
async def test_fuse_and_rerank_never_swallows_cancel_or_ssrf(exc: BaseException) -> None:
    router = _StubRerankRouter(exc=exc)
    c1 = _make_chunk(filename="a.pdf", semantic_rank=1)
    c2 = _make_chunk(filename="b.pdf", semantic_rank=2)

    with pytest.raises(type(exc)):
        await fuse_and_rerank(
            "query",
            [c1, c2],
            top_k=2,
            config=FusionConfig(rerank_enabled=True),
            model_router=router,  # type: ignore[arg-type]
        )


def test_escape_like_pattern_escapes_sql_wildcards() -> None:
    assert escape_like_pattern(r"ERR_409%foo\bar") == r"ERR\_409\%foo\\bar"


def test_extract_exact_lookup_tokens_handles_ascii_codes_clauses_and_bengali() -> None:
    query = "Check BRPD-14, ERR_409_IDEMPOTENCY, Section 12B, Clause 4.2, and ধারা ১২."
    tokens = extract_exact_lookup_tokens(query)

    assert "BRPD-14" in tokens
    assert "ERR_409_IDEMPOTENCY" in tokens
    assert "Section 12B" in tokens
    assert "Clause 4.2" in tokens
    assert any("ধারা" in tok and ("১২" in tok or "12" in tok) for tok in tokens)


def test_exact_boundary_matching_ascii_and_bengali_unicode() -> None:
    # ASCII: BRPD-14 matches BRPD-14, NOT BRPD-140; ERR_409_IDEMPOTENCY matches verbatim only.
    assert count_exact_code_matches("See (BRPD-14) circular.", ("BRPD-14",)) == ("BRPD-14",)
    assert count_exact_code_matches("See BRPD-140 circular.", ("BRPD-14",)) == ()
    assert count_exact_code_matches(
        "Code ERR_409_IDEMPOTENCY raised.", ("ERR_409_IDEMPOTENCY",)
    ) == ("ERR_409_IDEMPOTENCY",)
    assert (
        count_exact_code_matches("Code ERRX409XIDEMPOTENCY raised.", ("ERR_409_IDEMPOTENCY",)) == ()
    )
    assert (
        count_exact_code_matches("Code ERR_409_IDEMPOTENCY_V2 raised.", ("ERR_409_IDEMPOTENCY",))
        == ()
    )

    # Bengali clause token with dual digits (১২ / 12) matches cleanly without \b bugs.
    assert count_exact_code_matches("বাংলাদেশ ব্যাংক ধারা ১২ অনুযায়ী", ("ধারা ১২",)) == ("ধারা ১২",)
    assert count_exact_code_matches("বাংলাদেশ ব্যাংক ধারা 12 অনুযায়ী", ("ধারা ১২",)) == ("ধারা ১২",)
    assert count_exact_code_matches("বাংলাদেশ ব্যাংক ধারা ১২ 12 অনুযায়ী", ("ধারা ১২",)) == ("ধারা ১২",)
    assert count_exact_code_matches("বাংলাদেশ ব্যাংক ধারা ১২৩ অনুযায়ী", ("ধারা ১২",)) == ()
    assert count_exact_code_matches("বাংলাদেশ ব্যাংক উপধারা ১২ অনুযায়ী", ("ধারা ১২",)) == ()


def test_retrieval_filters_from_scope_handles_empty_lists() -> None:
    empty_docs = RetrievalFilters.from_scope(
        scope_mode="documents",
        scope_document_ids=[],
        scope_tags=None,
    )
    assert empty_docs.is_empty_match() is True

    empty_tags = RetrievalFilters.from_scope(
        scope_mode="tags",
        scope_document_ids=None,
        scope_tags=[],
    )
    assert empty_tags.is_empty_match() is True

    all_scope = RetrievalFilters.from_scope(
        scope_mode="all",
        scope_document_ids=[],
        scope_tags=[],
    )
    assert all_scope.is_empty_match() is False
    assert all_scope.document_ids is None
    assert all_scope.tags is None


def test_config_validation_rejects_bad_values() -> None:
    with pytest.raises(ValueError, match="rrf_k"):
        FusionConfig(rrf_k=0)
    with pytest.raises(ValueError, match="max_per_document"):
        FusionConfig(max_per_document=0)
    with pytest.raises(ValueError, match="weight"):
        FusionConfig(exact_code_weight=-0.5)
    with pytest.raises(ValueError, match="semantic_top_k"):
        HybridSearchConfig(semantic_top_k=0)
    with pytest.raises(ValueError, match="trgm_similarity_threshold"):
        HybridSearchConfig(trgm_similarity_threshold=1.5)
