from __future__ import annotations

from typing import TYPE_CHECKING, Any

from provena.core.logging import redact_text, redact_value
from provena.db.models.chat import TRACE_STEP_STATUSES, TRACE_STEP_TYPES
from provena.retrieval.contracts import (
    PipelineEvent,
    PipelineEventEmitter,
    TraceCollector,
    TraceStepRecord,
    emit_pipeline_event,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

_VALID_STEP_TYPES: frozenset[str] = frozenset(TRACE_STEP_TYPES)
_VALID_STEP_STATUSES: frozenset[str] = frozenset(TRACE_STEP_STATUSES)


def _scrub_files(files: Sequence[str]) -> tuple[str, ...]:
    cleaned: list[str] = []
    for item in files:
        safe = redact_text(item).strip()
        if safe:
            cleaned.append(safe)
    return tuple(cleaned)


def _scrub_mapping(value: dict[str, Any] | None) -> dict[str, Any] | None:
    if value is None:
        return None
    scrubbed = redact_value(value)
    return scrubbed if isinstance(scrubbed, dict) else {"note": redact_text(str(scrubbed))}


class DecisionTrace:
    """Ordered millisecond DecisionTrace collector with recursive secret scrubbing & SSE emit.

    Implements TraceCollector. When wrapping an external TraceCollector sink (e.g.,
    ListTraceCollector or an eval collector), every recorded secret-scrubbed step is forwarded
    to ``sink`` so ``sink.steps`` stays populated for the caller.
    """

    def __init__(
        self,
        emit: PipelineEventEmitter | None = None,
        *,
        sink: TraceCollector | None = None,
    ) -> None:
        self._emit = emit
        self._sink = sink if sink is not self else None
        self._steps: list[TraceStepRecord] = []

    @property
    def steps(self) -> tuple[TraceStepRecord, ...]:
        return tuple(self._steps)

    def scrub(self, value: Any) -> Any:
        """Recursively scrub secrets from structured trace or conflict metadata."""
        return redact_value(value)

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
        if step_type not in _VALID_STEP_TYPES:
            msg = f"Invalid trace step_type: {step_type!r}."
            raise ValueError(msg)
        if status not in _VALID_STEP_STATUSES:
            msg = f"Invalid trace step status: {status!r}."
            raise ValueError(msg)

        safe_label = redact_text(label).strip() or step_type
        safe_files = _scrub_files(referenced_files)
        safe_summary = _scrub_mapping(summary) if summary is not None else {}
        assert safe_summary is not None  # noqa: S101 — guaranteed non-None above
        safe_input = _scrub_mapping(input_summary)
        safe_output = _scrub_mapping(output_summary)
        safe_duration = max(0, int(duration_ms))
        safe_retrieved = max(0, int(retrieved_count))
        safe_kept = max(0, int(kept_count))

        if self._sink is not None:
            forwarded = self._sink.record(
                step_type=step_type,
                label=safe_label,
                referenced_files=safe_files,
                retrieved_count=safe_retrieved,
                kept_count=safe_kept,
                duration_ms=safe_duration,
                status=status,
                summary=safe_summary,
                input_summary=safe_input,
                output_summary=safe_output,
            )
            step = TraceStepRecord(
                step_order=forwarded.step_order,
                step_type=forwarded.step_type,
                label=forwarded.label,
                referenced_files=forwarded.referenced_files,
                retrieved_count=forwarded.retrieved_count,
                kept_count=forwarded.kept_count,
                duration_ms=max(0, forwarded.duration_ms),
                status=forwarded.status,
                summary=dict(forwarded.summary),
                input_summary=dict(forwarded.input_summary) if forwarded.input_summary else None,
                output_summary=dict(forwarded.output_summary) if forwarded.output_summary else None,
            )
        else:
            step = TraceStepRecord(
                step_order=len(self._steps),
                step_type=step_type,
                label=safe_label,
                referenced_files=safe_files,
                retrieved_count=safe_retrieved,
                kept_count=safe_kept,
                duration_ms=safe_duration,
                status=status,
                summary=safe_summary,
                input_summary=safe_input,
                output_summary=safe_output,
            )
        self._steps.append(step)
        return step

    async def emit_step(self, step: TraceStepRecord) -> None:
        """Emit a recorded TraceStepRecord over the live SSE emitter."""
        await emit_pipeline_event(
            self._emit,
            PipelineEvent(event_type="trace_step", payload=step.to_sse_payload()),
        )

    async def record_and_emit(  # noqa: PLR0913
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
        step = self.record(
            step_type=step_type,
            label=label,
            referenced_files=referenced_files,
            retrieved_count=retrieved_count,
            kept_count=kept_count,
            duration_ms=duration_ms,
            status=status,
            summary=summary,
            input_summary=input_summary,
            output_summary=output_summary,
        )
        await self.emit_step(step)
        return step

    async def emit_status(
        self,
        stage: str,
        label: str,
        *,
        doc_count: int,
        referenced_files: Sequence[str] = (),
    ) -> None:
        """Emit a live SSE status pill event containing scrubbed label & real filenames."""
        await emit_pipeline_event(
            self._emit,
            PipelineEvent(
                event_type="status",
                payload={
                    "stage": redact_text(stage).strip() or "search_hop",
                    "label": redact_text(label).strip() or stage,
                    "doc_count": max(0, int(doc_count)),
                    "referenced_files": list(_scrub_files(referenced_files)),
                },
            ),
        )
