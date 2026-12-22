from __future__ import annotations

from datetime import date, datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from provena.db.base import Base, sql_in_check

JOB_TYPES: tuple[str, ...] = (
    "ingest_document",
    "continue_vision",
    "reindex_workspace",
    "run_eval",
)
JOB_STATUSES: tuple[str, ...] = ("queued", "running", "succeeded", "failed", "cancelled")
QUOTA_BUCKET_TYPES: tuple[str, ...] = ("demo_global", "demo_ip", "demo_session")
RATE_LIMIT_BUCKET_TYPES: tuple[str, ...] = ("demo_ip", "demo_session")


class BackgroundJob(Base):
    __tablename__ = "background_jobs"
    __table_args__ = (
        CheckConstraint(sql_in_check("job_type", JOB_TYPES), name="job_type"),
        CheckConstraint(sql_in_check("status", JOB_STATUSES), name="status"),
        Index("ix_background_jobs_claim", "status", "next_run_at", "lease_expires_at"),
        Index("ix_background_jobs_target_id", "target_id"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    job_type: Mapped[str] = mapped_column(Text(), nullable=False)
    workspace_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=True,
    )
    target_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    payload_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB(), server_default=text("'{}'::jsonb"), nullable=False
    )
    status: Mapped[str] = mapped_column(Text(), nullable=False)
    lease_owner: Mapped[str | None] = mapped_column(Text(), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    progress_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB(), server_default=text("'{}'::jsonb"), nullable=False
    )
    attempts: Mapped[int] = mapped_column(Integer(), server_default=text("0"), nullable=False)
    max_attempts: Mapped[int] = mapped_column(Integer(), server_default=text("3"), nullable=False)
    last_error: Mapped[str | None] = mapped_column(Text(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class QuotaUsageDaily(Base):
    __tablename__ = "quota_usage_daily"
    __table_args__ = (
        CheckConstraint(sql_in_check("bucket_type", QUOTA_BUCKET_TYPES), name="type"),
    )

    usage_date: Mapped[date] = mapped_column(Date(), primary_key=True)
    bucket_type: Mapped[str] = mapped_column(Text(), primary_key=True)
    bucket_key: Mapped[str] = mapped_column(Text(), primary_key=True)
    query_count: Mapped[int] = mapped_column(Integer(), server_default=text("0"), nullable=False)
    token_count: Mapped[int] = mapped_column(BigInteger(), server_default=text("0"), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class DemoRateLimitBucket(Base):
    """Hourly sliding-window sub-buckets for Layer 3 Demo session & IP rate limiting."""

    __tablename__ = "demo_rate_limit_buckets"
    __table_args__ = (
        CheckConstraint(sql_in_check("bucket_type", RATE_LIMIT_BUCKET_TYPES), name="bucket_type"),
        CheckConstraint("hit_count >= 0", name="hit_count_non_negative"),
        Index("ix_demo_rate_limit_buckets_expires_at", "expires_at"),
    )

    bucket_type: Mapped[str] = mapped_column(Text(), primary_key=True)
    bucket_key: Mapped[str] = mapped_column(Text(), primary_key=True)
    window_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    hit_count: Mapped[int] = mapped_column(Integer(), server_default=text("0"), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class DemoResponseCache(Base):
    __tablename__ = "demo_response_cache"
    __table_args__ = (Index("ix_demo_response_cache_expires_at", "expires_at"),)

    cache_key: Mapped[str] = mapped_column(Text(), primary_key=True)
    starter_prompt_id: Mapped[str] = mapped_column(Text(), nullable=False)
    demo_corpus_hash: Mapped[str] = mapped_column(Text(), nullable=False)
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSONB(), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    hit_count: Mapped[int] = mapped_column(Integer(), server_default=text("0"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
