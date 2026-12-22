from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from provena.db.base import Base, sql_in_check

EVAL_CATEGORIES: tuple[str, ...] = (
    "single_doc",
    "multi_doc_cross_check",
    "scanned_table",
    "unanswerable",
)
EVAL_PIPELINE_MODES: tuple[str, ...] = ("provena", "basic_baseline")
EVAL_RUN_STATUSES: tuple[str, ...] = (
    "queued",
    "running",
    "paused_rate_limit",
    "completed",
    "failed",
    "cancelled",
)
EVAL_RESULT_STATUSES: tuple[str, ...] = ("pending", "passed", "needs_review", "failed", "error")
ROOT_CAUSE_TAGS: tuple[str, ...] = ("none", "ingestion", "retrieval", "reasoning", "hallucination")


class EvalDataset(Base):
    __tablename__ = "eval_datasets"
    __table_args__ = (Index("ix_eval_datasets_workspace_id", "workspace_id"),)

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    workspace_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(Text(), nullable=False)
    description: Mapped[str | None] = mapped_column(Text(), nullable=True)
    is_seeded_demo: Mapped[bool] = mapped_column(
        Boolean(), server_default=text("false"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class EvalCase(Base):
    __tablename__ = "eval_cases"
    __table_args__ = (
        CheckConstraint(sql_in_check("category", EVAL_CATEGORIES), name="category"),
        UniqueConstraint("dataset_id", "case_code", name="uq_eval_cases_dataset_code"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    dataset_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("eval_datasets.id", ondelete="CASCADE"),
        nullable=False,
    )
    case_code: Mapped[str] = mapped_column(Text(), nullable=False)
    category: Mapped[str] = mapped_column(Text(), nullable=False)
    question: Mapped[str] = mapped_column(Text(), nullable=False)
    expected_answer: Mapped[str] = mapped_column(Text(), nullable=False)
    expected_sources_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB(), server_default=text("'[]'::jsonb"), nullable=False
    )
    should_abstain: Mapped[bool] = mapped_column(
        Boolean(), server_default=text("false"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class EvalRun(Base):
    __tablename__ = "eval_runs"
    __table_args__ = (
        CheckConstraint(sql_in_check("pipeline_mode", EVAL_PIPELINE_MODES), name="pipeline_mode"),
        CheckConstraint(sql_in_check("status", EVAL_RUN_STATUSES), name="status"),
        Index("ix_eval_runs_dataset_created", "dataset_id", text("created_at DESC")),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    dataset_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("eval_datasets.id", ondelete="CASCADE"),
        nullable=False,
    )
    workspace_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
    )
    pipeline_mode: Mapped[str] = mapped_column(Text(), nullable=False)
    status: Mapped[str] = mapped_column(Text(), nullable=False)
    pacing_delay_ms: Mapped[int] = mapped_column(
        Integer(), server_default=text("0"), nullable=False
    )
    judge_provider_id: Mapped[str | None] = mapped_column(Text(), nullable=True)
    judge_model_id: Mapped[str | None] = mapped_column(Text(), nullable=True)
    total_cases: Mapped[int] = mapped_column(Integer(), server_default=text("0"), nullable=False)
    completed_cases: Mapped[int] = mapped_column(
        Integer(), server_default=text("0"), nullable=False
    )
    avg_retrieval_recall: Mapped[float | None] = mapped_column(Float(), nullable=True)
    avg_faithfulness: Mapped[float | None] = mapped_column(Float(), nullable=True)
    avg_answer_correctness: Mapped[float | None] = mapped_column(Float(), nullable=True)
    abstain_accuracy: Mapped[float | None] = mapped_column(Float(), nullable=True)
    avg_inference_latency_ms: Mapped[float | None] = mapped_column(Float(), nullable=True)
    avg_pacing_delay_ms: Mapped[float | None] = mapped_column(Float(), nullable=True)
    total_cost_usd: Mapped[Decimal] = mapped_column(
        Numeric(12, 6), server_default=text("0"), nullable=False
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error_summary: Mapped[str | None] = mapped_column(Text(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class EvalResult(Base):
    __tablename__ = "eval_results"
    __table_args__ = (
        CheckConstraint(sql_in_check("status", EVAL_RESULT_STATUSES), name="status"),
        CheckConstraint(sql_in_check("root_cause_tag", ROOT_CAUSE_TAGS), name="root_cause_tag"),
        UniqueConstraint("run_id", "case_id", name="uq_eval_results_run_case"),
        Index("ix_eval_results_run_status", "run_id", "status"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    run_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("eval_runs.id", ondelete="CASCADE"),
        nullable=False,
    )
    case_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("eval_cases.id", ondelete="CASCADE"),
        nullable=False,
    )
    status: Mapped[str] = mapped_column(Text(), nullable=False)
    actual_answer: Mapped[str | None] = mapped_column(Text(), nullable=True)
    abstained: Mapped[bool | None] = mapped_column(Boolean(), nullable=True)
    confidence: Mapped[str | None] = mapped_column(Text(), nullable=True)
    retrieved_sources_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB(), server_default=text("'[]'::jsonb"), nullable=False
    )
    trace_snapshot_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB(), server_default=text("'[]'::jsonb"), nullable=False
    )
    retrieval_recall: Mapped[float | None] = mapped_column(Float(), nullable=True)
    citation_hit_rate: Mapped[float | None] = mapped_column(Float(), nullable=True)
    faithfulness: Mapped[float | None] = mapped_column(Float(), nullable=True)
    answer_correctness: Mapped[float | None] = mapped_column(Float(), nullable=True)
    abstain_correct: Mapped[bool | None] = mapped_column(Boolean(), nullable=True)
    inference_latency_ms: Mapped[int | None] = mapped_column(Integer(), nullable=True)
    pacing_delay_ms: Mapped[int | None] = mapped_column(Integer(), nullable=True)
    judge_latency_ms: Mapped[int | None] = mapped_column(Integer(), nullable=True)
    estimated_cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 6), nullable=True)
    judge_rationale: Mapped[str | None] = mapped_column(Text(), nullable=True)
    root_cause_tag: Mapped[str] = mapped_column(
        Text(), server_default=text("'none'"), nullable=False
    )
    root_cause_note: Mapped[str | None] = mapped_column(Text(), nullable=True)
    attempt_count: Mapped[int] = mapped_column(Integer(), server_default=text("0"), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
