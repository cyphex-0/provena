from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from provena.db.base import Base, sql_in_check

TITLE_SOURCES: tuple[str, ...] = ("auto", "user")
SCOPE_MODES: tuple[str, ...] = ("all", "documents", "tags")
MESSAGE_ROLES: tuple[str, ...] = ("user", "assistant")
MESSAGE_STATUSES: tuple[str, ...] = ("streaming", "complete", "stopped", "error")
CONFIDENCE_LEVELS: tuple[str, ...] = ("high", "medium", "not_found")
CONFLICT_STATUSES: tuple[str, ...] = ("none", "update_detected", "unresolved_conflict")
PIPELINE_MODES: tuple[str, ...] = ("provena", "basic_baseline")
TRACE_STEP_TYPES: tuple[str, ...] = (
    "classify",
    "followup_resolve",
    "decompose",
    "search_hop",
    "rerank",
    "conflict_check",
    "self_grade",
    "rewrite",
    "synthesize",
    "verify_citations",
    "failover",
)
TRACE_STEP_STATUSES: tuple[str, ...] = ("running", "ok", "skipped", "warning", "error")


class Conversation(Base):
    __tablename__ = "conversations"
    __table_args__ = (
        CheckConstraint("num_nonnulls(owner_user_id, owner_session_id) = 1", name="single_owner"),
        CheckConstraint(sql_in_check("title_source", TITLE_SOURCES), name="title_source"),
        CheckConstraint(sql_in_check("scope_mode", SCOPE_MODES), name="scope_mode"),
        Index(
            "ix_conversations_owner_updated",
            "workspace_id",
            "owner_user_id",
            "owner_session_id",
            text("updated_at DESC"),
        ),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    workspace_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
    )
    owner_user_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=True,
    )
    owner_session_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("user_sessions.id", ondelete="CASCADE"),
        nullable=True,
    )
    title: Mapped[str] = mapped_column(Text(), nullable=False)
    title_source: Mapped[str] = mapped_column(Text(), server_default=text("'auto'"), nullable=False)
    scope_mode: Mapped[str] = mapped_column(Text(), server_default=text("'all'"), nullable=False)
    scope_document_ids: Mapped[list[UUID]] = mapped_column(
        ARRAY(PG_UUID(as_uuid=True)), server_default=text("'{}'::uuid[]"), nullable=False
    )
    scope_tags: Mapped[list[str]] = mapped_column(
        ARRAY(Text()), server_default=text("'{}'::text[]"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class Message(Base):
    __tablename__ = "messages"
    __table_args__ = (
        CheckConstraint(sql_in_check("role", MESSAGE_ROLES), name="role"),
        CheckConstraint(sql_in_check("status", MESSAGE_STATUSES), name="status"),
        CheckConstraint(
            sql_in_check("confidence", CONFIDENCE_LEVELS, nullable=True),
            name="confidence",
        ),
        CheckConstraint(sql_in_check("conflict_status", CONFLICT_STATUSES), name="conflict_status"),
        CheckConstraint(sql_in_check("pipeline_mode", PIPELINE_MODES), name="pipeline_mode"),
        Index("ix_messages_conversation_created", "conversation_id", text("created_at ASC")),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    conversation_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("conversations.id", ondelete="CASCADE"),
        nullable=False,
    )
    role: Mapped[str] = mapped_column(Text(), nullable=False)
    content_markdown: Mapped[str] = mapped_column(Text(), server_default=text("''"), nullable=False)
    status: Mapped[str] = mapped_column(Text(), nullable=False)
    confidence: Mapped[str | None] = mapped_column(Text(), nullable=True)
    cross_checked_doc_count: Mapped[int] = mapped_column(
        Integer(), server_default=text("0"), nullable=False
    )
    conflict_status: Mapped[str] = mapped_column(
        Text(), server_default=text("'none'"), nullable=False
    )
    conflict_summary_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB(), nullable=True)
    abstained: Mapped[bool] = mapped_column(Boolean(), server_default=text("false"), nullable=False)
    is_cached_demo: Mapped[bool] = mapped_column(
        Boolean(), server_default=text("false"), nullable=False
    )
    pipeline_mode: Mapped[str] = mapped_column(
        Text(), server_default=text("'provena'"), nullable=False
    )
    provider_id: Mapped[str | None] = mapped_column(Text(), nullable=True)
    model_id: Mapped[str | None] = mapped_column(Text(), nullable=True)
    latency_ms: Mapped[int | None] = mapped_column(Integer(), nullable=True)
    input_tokens: Mapped[int] = mapped_column(Integer(), server_default=text("0"), nullable=False)
    output_tokens: Mapped[int] = mapped_column(Integer(), server_default=text("0"), nullable=False)
    estimated_cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 6), nullable=True)
    failover_events_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB(), server_default=text("'[]'::jsonb"), nullable=False
    )
    error_code: Mapped[str | None] = mapped_column(Text(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class MessageCitation(Base):
    __tablename__ = "message_citations"
    __table_args__ = (Index("ix_message_citations_message_id", "message_id"),)

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    message_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("messages.id", ondelete="CASCADE"),
        nullable=False,
    )
    citation_key: Mapped[str] = mapped_column(Text(), nullable=False)
    document_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("documents.id", ondelete="SET NULL"),
        nullable=True,
    )
    document_filename: Mapped[str] = mapped_column(Text(), nullable=False)
    chunk_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("document_chunks.id", ondelete="SET NULL"),
        nullable=True,
    )
    primary_page: Mapped[int] = mapped_column(Integer(), nullable=False)
    page_numbers: Mapped[list[int]] = mapped_column(ARRAY(Integer()), nullable=False)
    section_heading: Mapped[str | None] = mapped_column(Text(), nullable=True)
    excerpt: Mapped[str] = mapped_column(Text(), nullable=False)
    low_ocr_confidence: Mapped[bool] = mapped_column(
        Boolean(), server_default=text("false"), nullable=False
    )
    verified: Mapped[bool] = mapped_column(Boolean(), server_default=text("true"), nullable=False)


class TraceStep(Base):
    __tablename__ = "trace_steps"
    __table_args__ = (
        CheckConstraint(sql_in_check("step_type", TRACE_STEP_TYPES), name="step_type"),
        CheckConstraint(sql_in_check("status", TRACE_STEP_STATUSES), name="status"),
        UniqueConstraint("message_id", "step_order", name="uq_trace_steps_message_order"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    message_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("messages.id", ondelete="CASCADE"),
        nullable=False,
    )
    step_order: Mapped[int] = mapped_column(Integer(), nullable=False)
    step_type: Mapped[str] = mapped_column(Text(), nullable=False)
    label: Mapped[str] = mapped_column(Text(), nullable=False)
    input_summary_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB(), nullable=True)
    output_summary_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB(), nullable=True)
    referenced_files: Mapped[list[str]] = mapped_column(
        ARRAY(Text()), server_default=text("'{}'::text[]"), nullable=False
    )
    retrieved_count: Mapped[int] = mapped_column(
        Integer(), server_default=text("0"), nullable=False
    )
    kept_count: Mapped[int] = mapped_column(Integer(), server_default=text("0"), nullable=False)
    duration_ms: Mapped[int] = mapped_column(Integer(), server_default=text("0"), nullable=False)
    status: Mapped[str] = mapped_column(Text(), nullable=False)
