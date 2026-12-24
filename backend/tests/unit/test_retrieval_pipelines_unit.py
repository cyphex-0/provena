from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from jsonschema import Draft202012Validator

from provena.providers.adapters.base import ChatRequest, ChatResponse, FailoverEvent, TokenUsage
from provena.retrieval.hybrid import ResolvedEmbeddingSpace, RetrievedChunk
from provena.retrieval.pipelines import (
    BasicVectorBaselinePipeline,
    CitationRecord,
    ListTraceCollector,
    PipelineContext,
    PipelineEvent,
    RetrievalQAPipeline,
    TraceStepRecord,
)

pytestmark = pytest.mark.unit

SSE_SCHEMA_PATH = Path(__file__).resolve().parents[3] / "contracts" / "sse-events.schema.json"


def _load_sse_validator() -> Draft202012Validator:
    schema = json.loads(SSE_SCHEMA_PATH.read_text(encoding="utf-8"))
    return Draft202012Validator(schema)


def _dummy_chunk(
    *,
    low_ocr: bool = False,
    page_numbers: tuple[int, ...] = (1, 2),
) -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=uuid4(),
        document_id=uuid4(),
        document_filename="Annexure_B.pdf",
        document_date=None,
        document_year=2024,
        doc_type="scanned",
        chunk_index=0,
        primary_page=page_numbers[0],
        page_numbers=page_numbers,
        table_group_id="tbl_p1_t0",
        section_heading="Rates",
        content="Small Enterprise standard rate is 11.50%.",
        low_ocr_confidence=low_ocr,
        tags=("2024",),
        semantic_distance=0.12,
        semantic_rank=1,
        fts_score=None,
        fts_rank=None,
        exact_score=None,
        exact_rank=None,
        exact_code_matches=(),
    )


class _SpyRouter:
    def __init__(self, *, emit_failover: bool = False) -> None:
        self.chat_calls: list[tuple[ChatRequest, str]] = []
        self.rerank_calls = 0
        self._emit_failover = emit_failover

    async def chat(  # noqa: PLR0913
        self,
        request: ChatRequest,
        *,
        role: str = "final_synthesizer",
        principal: object = None,  # noqa: ARG002
        workspace_id: object = None,  # noqa: ARG002
        override: object = None,  # noqa: ARG002
        on_failover: Any = None,
    ) -> ChatResponse:
        self.chat_calls.append((request, role))
        if self._emit_failover and on_failover is not None:
            await on_failover(
                FailoverEvent(
                    from_provider="gemini",
                    to_provider="openrouter",
                    reason_code="rate_limited",
                    message="Switched provider.",
                )
            )
        return ChatResponse(
            text="The rate is 11.50% [[c1]] and unsupported [[c99]].",
            provider_id="openrouter",
            model_id="test-model",
            usage=TokenUsage(input_tokens=40, output_tokens=15),
            latency_ms=85,
            estimated_cost_usd=Decimal("0.000000"),
        )

    async def rerank(self, *args: Any, **kwargs: Any) -> Any:  # noqa: ARG002
        self.rerank_calls += 1
        msg = "BasicVectorBaselinePipeline must NEVER call rerank."
        raise AssertionError(msg)


def test_retrieval_qa_pipeline_abc_cannot_be_instantiated() -> None:
    with pytest.raises(TypeError):
        RetrievalQAPipeline()  # type: ignore[abstract]


def test_trace_and_citation_records_conform_to_sse_schema() -> None:
    validator = _load_sse_validator()
    citation = CitationRecord(
        citation_key="c1",
        document_id=uuid4(),
        document_filename="BRPD_Circular_14_2025.pdf",
        chunk_id=uuid4(),
        primary_page=1,
        page_numbers=(1, 2),
        section_heading="Caps",
        excerpt="Ceiling updated to BDT 75 lakh.",
        low_ocr_confidence=False,
    )
    step = TraceStepRecord(
        step_order=0,
        step_type="search_hop",
        label="Vector-only baseline search",
        referenced_files=("BRPD_Circular_14_2025.pdf",),
        retrieved_count=3,
        kept_count=3,
        duration_ms=12,
        status="ok",
        summary={"note": "vector_only_baseline"},
    )
    validator.validate({"event": "citation", "data": citation.to_sse_payload()})
    validator.validate({"event": "trace_step", "data": step.to_sse_payload()})


async def test_basic_baseline_empty_retrieval_abstains_with_zero_llm_calls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws_id = uuid4()
    space = ResolvedEmbeddingSpace(
        workspace_id=ws_id,
        profile_id=uuid4(),
        space_key="test_space",
        dimensions=768,
        profile_config=None,  # type: ignore[arg-type]
    )

    async def _fake_vec_search(*args: Any, **kwargs: Any) -> Any:  # noqa: ARG001
        return [], space, 5

    monkeypatch.setattr("provena.retrieval.pipelines.vector_only_search", _fake_vec_search)
    router = _SpyRouter()
    pipeline = BasicVectorBaselinePipeline(
        session_factory=None,  # type: ignore[arg-type]
        settings=None,  # type: ignore[arg-type]
        catalog=None,  # type: ignore[arg-type]
        model_router=router,  # type: ignore[arg-type]
    )
    trace = ListTraceCollector()
    result = await pipeline.run(
        "বাংলাদেশের নীতিমালা কী?",
        PipelineContext(workspace_id=ws_id, top_k=4),
        trace,
    )

    assert result.pipeline_mode == "basic_baseline"
    assert result.abstained is True
    assert result.confidence == "not_found"
    assert result.citations == ()
    assert result.cross_checked_doc_count == 0
    assert result.conflict_status == "none"
    assert result.conflict_summary is None
    assert router.chat_calls == []
    assert router.rerank_calls == 0


async def test_basic_baseline_forwards_failover_events_and_aligns_citations(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws_id = uuid4()
    space = ResolvedEmbeddingSpace(
        workspace_id=ws_id,
        profile_id=uuid4(),
        space_key="test_space",
        dimensions=768,
        profile_config=None,  # type: ignore[arg-type]
    )
    chunk = _dummy_chunk(low_ocr=True, page_numbers=(1, 2))

    async def _fake_vec_search(*args: Any, **kwargs: Any) -> Any:  # noqa: ARG001
        on_failover = kwargs.get("on_failover")
        if on_failover is not None:
            await on_failover(
                FailoverEvent(
                    from_provider="cf",
                    to_provider="gemini",
                    reason_code="timeout",
                    message="Embed failover.",
                )
            )
        return [chunk], space, 7

    monkeypatch.setattr("provena.retrieval.pipelines.vector_only_search", _fake_vec_search)
    router = _SpyRouter(emit_failover=True)
    pipeline = BasicVectorBaselinePipeline(
        session_factory=None,  # type: ignore[arg-type]
        settings=None,  # type: ignore[arg-type]
        catalog=None,  # type: ignore[arg-type]
        model_router=router,  # type: ignore[arg-type]
    )
    emitted: list[PipelineEvent] = []
    trace = ListTraceCollector()

    async def _emit(ev: PipelineEvent) -> None:
        emitted.append(ev)

    result = await pipeline.run(
        "What is the Small Enterprise rate?",
        PipelineContext(workspace_id=ws_id, top_k=4),
        trace,
        _emit,
    )

    assert len(router.chat_calls) == 1
    assert router.rerank_calls == 0
    assert result.pipeline_mode == "basic_baseline"
    assert result.confidence == "medium"
    assert result.cross_checked_doc_count == 1
    assert result.conflict_status == "none"
    assert result.conflict_summary is None
    assert [c.citation_key for c in result.citations] == ["c1"]
    assert result.citations[0].chunk_id == chunk.chunk_id
    assert len(result.failover_events) == 2
    failover_toasts = [ev for ev in emitted if ev.event_type == "failover_toast"]
    assert len(failover_toasts) == 2
    step_types = {s.step_type for s in result.trace_steps}
    assert step_types == {"search_hop", "synthesize"}
    assert not ({"decompose", "conflict_check", "self_grade", "rewrite", "rerank"} & step_types)
    validator = _load_sse_validator()
    for ev in emitted:
        validator.validate({"event": ev.event_type, "data": ev.payload})
