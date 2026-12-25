from __future__ import annotations

import inspect
from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal, Protocol, runtime_checkable

from provena.retrieval.hybrid import RetrievalFilters, RetrievedChunk

if TYPE_CHECKING:
    from decimal import Decimal
    from uuid import UUID

    from provena.auth.service import Principal
    from provena.providers.adapters.base import FailoverEvent
    from provena.providers.router import FailoverCallback

PipelineMode = Literal["provena", "basic_baseline"]
ConfidenceLevel = Literal["high", "medium", "not_found"]
ConflictStatus = Literal["none", "update_detected", "unresolved_conflict"]
PipelineEventType = Literal["status", "trace_step", "token", "citation", "failover_toast"]


@dataclass(frozen=True)
class ConversationTurn:
    """Minimal prior conversation message passed into QA pipelines."""

    role: Literal["user", "assistant"]
    content: str


@dataclass(frozen=True)
class TraceStepRecord:
    """Ordered Decision Trace step aligned with trace_steps table & SSE trace_step payload."""

    step_order: int
    step_type: str
    label: str
    referenced_files: tuple[str, ...] = ()
    retrieved_count: int = 0
    kept_count: int = 0
    duration_ms: int = 0
    status: str = "ok"
    summary: dict[str, Any] = field(default_factory=dict)
    input_summary: dict[str, Any] | None = None
    output_summary: dict[str, Any] | None = None

    def to_sse_payload(self) -> dict[str, Any]:
        """Serialize strictly the 9 schema-allowed SSE trace_step keys."""
        return {
            "step_order": self.step_order,
            "step_type": self.step_type,
            "label": self.label,
            "referenced_files": list(self.referenced_files),
            "retrieved_count": self.retrieved_count,
            "kept_count": self.kept_count,
            "duration_ms": self.duration_ms,
            "status": self.status,
            "summary": dict(self.summary),
        }


@runtime_checkable
class TraceCollector(Protocol):
    """Protocol implemented by ListTraceCollector (P14) and DecisionTrace (P15)."""

    @property
    def steps(self) -> tuple[TraceStepRecord, ...]: ...

    def record(  # noqa: PLR0913
        self,
        *,
        step_type: str,
        label: str,
        referenced_files: tuple[str, ...] = (),
        retrieved_count: int = 0,
        kept_count: int = 0,
        duration_ms: int = 0,
        status: str = "ok",
        summary: dict[str, Any] | None = None,
        input_summary: dict[str, Any] | None = None,
        output_summary: dict[str, Any] | None = None,
    ) -> TraceStepRecord: ...


class ListTraceCollector:
    """Lightweight in-memory TraceCollector for P14 baseline, tests, and offline evals."""

    def __init__(self) -> None:
        self._steps: list[TraceStepRecord] = []

    @property
    def steps(self) -> tuple[TraceStepRecord, ...]:
        return tuple(self._steps)

    def record(  # noqa: PLR0913
        self,
        *,
        step_type: str,
        label: str,
        referenced_files: tuple[str, ...] = (),
        retrieved_count: int = 0,
        kept_count: int = 0,
        duration_ms: int = 0,
        status: str = "ok",
        summary: dict[str, Any] | None = None,
        input_summary: dict[str, Any] | None = None,
        output_summary: dict[str, Any] | None = None,
    ) -> TraceStepRecord:
        step = TraceStepRecord(
            step_order=len(self._steps),
            step_type=step_type,
            label=label,
            referenced_files=referenced_files,
            retrieved_count=retrieved_count,
            kept_count=kept_count,
            duration_ms=max(0, duration_ms),
            status=status,
            summary=dict(summary) if summary is not None else {},
            input_summary=dict(input_summary) if input_summary is not None else None,
            output_summary=dict(output_summary) if output_summary is not None else None,
        )
        self._steps.append(step)
        return step


@dataclass(frozen=True)
class PipelineEvent:
    """Normalized pipeline event streamed out by Chat SSE (P16)."""

    event_type: PipelineEventType
    payload: dict[str, Any]


PipelineEventEmitter = Callable[[PipelineEvent], Awaitable[None] | None]


async def emit_pipeline_event(emit: PipelineEventEmitter | None, event: PipelineEvent) -> None:
    """Invoke sync or async PipelineEventEmitter callback safely."""
    if emit is None:
        return
    result = emit(event)
    if inspect.isawaitable(result):
        await result


@dataclass(frozen=True)
class CitationRecord:
    """Verified citation record aligned with message_citations & SSE citation payload."""

    citation_key: str
    document_id: UUID
    document_filename: str
    chunk_id: UUID
    primary_page: int
    page_numbers: tuple[int, ...]
    section_heading: str | None
    excerpt: str
    low_ocr_confidence: bool
    verified: bool = True

    def to_sse_payload(self) -> dict[str, Any]:
        """Serialize strictly the 8 schema-allowed SSE citation keys."""
        unique_pages = list(dict.fromkeys(p for p in self.page_numbers if p >= 1))
        if not unique_pages:
            unique_pages = [max(1, self.primary_page)]
        return {
            "citation_key": self.citation_key,
            "document_id": str(self.document_id),
            "document_filename": self.document_filename,
            "primary_page": max(1, self.primary_page),
            "page_numbers": unique_pages,
            "section_heading": self.section_heading,
            "excerpt": self.excerpt,
            "low_ocr_confidence": self.low_ocr_confidence,
        }


@dataclass(frozen=True)
class PipelineContext:
    """Shared execution context consumed by both BasicVectorBaseline & ProvenaAgentic pipelines."""

    workspace_id: UUID
    principal: Principal | None = None
    conversation_history: tuple[ConversationTurn, ...] = ()
    filters: RetrievalFilters = field(default_factory=RetrievalFilters)
    embedding_profile_id: UUID | None = None
    query_embedding: tuple[float, ...] | None = None
    top_k: int = 6
    max_output_tokens: int = 1024
    max_hops: int = 2
    max_prompt_chars: int | None = None
    is_demo: bool = False
    strict_byok_only: bool = False
    on_failover: FailoverCallback | None = None


@dataclass(frozen=True)
class PipelineResult:
    """Standard output contract consumed by Chat SSE (P16) & Evaluation Harness (P18)."""

    pipeline_mode: PipelineMode
    content_markdown: str
    citations: tuple[CitationRecord, ...]
    retrieved_chunks: tuple[RetrievedChunk, ...]
    confidence: ConfidenceLevel
    cross_checked_doc_count: int
    conflict_status: ConflictStatus
    conflict_summary: dict[str, Any] | None
    abstained: bool
    provider_id: str | None
    model_id: str | None
    latency_ms: int
    input_tokens: int
    output_tokens: int
    estimated_cost_usd: Decimal | None
    failover_events: tuple[FailoverEvent, ...]
    trace_steps: tuple[TraceStepRecord, ...]


class RetrievalQAPipeline(ABC):
    """Strategy ABC guaranteeing apples-to-apples A/B fidelity across Baseline and Provena."""

    mode: PipelineMode

    @abstractmethod
    async def run(
        self,
        query: str,
        context: PipelineContext,
        trace: TraceCollector,
        emit: PipelineEventEmitter | None = None,
    ) -> PipelineResult:
        """Execute retrieval and answer generation over the target workspace corpus."""
