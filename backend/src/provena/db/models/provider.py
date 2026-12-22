from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    Numeric,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from provena.db.base import Base, sql_in_check

ROUTING_ROLES: tuple[str, ...] = (
    "vision_parser",
    "fast_router",
    "final_synthesizer",
    "embedding",
    "reranker",
    "eval_judge",
)
FALLBACK_ROLE_GROUPS: tuple[str, ...] = ("llm", "vision", "embedding", "reranker")
USAGE_EVENT_STATUSES: tuple[str, ...] = ("ok", "rate_limited", "error", "failover_skipped")


class ProviderCredential(Base):
    __tablename__ = "provider_credentials"
    __table_args__ = (
        CheckConstraint("num_nonnulls(owner_user_id, owner_session_id) = 1", name="single_owner"),
        Index(
            "uq_provider_credentials_user_provider",
            "owner_user_id",
            "provider_id",
            unique=True,
            postgresql_where=text("owner_user_id IS NOT NULL"),
        ),
        Index(
            "uq_provider_credentials_session_provider",
            "owner_session_id",
            "provider_id",
            unique=True,
            postgresql_where=text("owner_session_id IS NOT NULL"),
        ),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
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
    provider_id: Mapped[str] = mapped_column(Text(), nullable=False)
    custom_base_url: Mapped[str | None] = mapped_column(Text(), nullable=True)
    encrypted_dek: Mapped[bytes] = mapped_column(LargeBinary(), nullable=False)
    dek_nonce: Mapped[bytes] = mapped_column(LargeBinary(), nullable=False)
    encrypted_secret: Mapped[bytes] = mapped_column(LargeBinary(), nullable=False)
    secret_nonce: Mapped[bytes] = mapped_column(LargeBinary(), nullable=False)
    kek_version: Mapped[str] = mapped_column(Text(), nullable=False)
    hmac_fingerprint: Mapped[str] = mapped_column(Text(), nullable=False)
    key_last4: Mapped[str] = mapped_column(Text(), nullable=False)
    key_prefix_hint: Mapped[str] = mapped_column(Text(), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean(), server_default=text("true"), nullable=False)
    data_collection_deny: Mapped[bool] = mapped_column(
        Boolean(), server_default=text("false"), nullable=False
    )
    last_test_status: Mapped[str | None] = mapped_column(Text(), nullable=True)
    last_test_latency_ms: Mapped[int | None] = mapped_column(Integer(), nullable=True)
    last_test_error: Mapped[str | None] = mapped_column(Text(), nullable=True)
    last_tested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class RoutingConfig(Base):
    __tablename__ = "routing_configs"
    __table_args__ = (
        CheckConstraint("num_nonnulls(owner_user_id, owner_session_id) = 1", name="single_owner"),
        CheckConstraint(sql_in_check("role", ROUTING_ROLES), name="role"),
        Index(
            "uq_routing_configs_user_role",
            "owner_user_id",
            "role",
            unique=True,
            postgresql_where=text("owner_user_id IS NOT NULL"),
        ),
        Index(
            "uq_routing_configs_session_role",
            "owner_session_id",
            "role",
            unique=True,
            postgresql_where=text("owner_session_id IS NOT NULL"),
        ),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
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
    role: Mapped[str] = mapped_column(Text(), nullable=False)
    provider_id: Mapped[str] = mapped_column(Text(), nullable=False)
    model_id: Mapped[str] = mapped_column(Text(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class FallbackPriority(Base):
    __tablename__ = "fallback_priorities"
    __table_args__ = (
        CheckConstraint("num_nonnulls(owner_user_id, owner_session_id) = 1", name="single_owner"),
        CheckConstraint(sql_in_check("role_group", FALLBACK_ROLE_GROUPS), name="role_group"),
        Index(
            "uq_fallback_priorities_user_group_order",
            "owner_user_id",
            "role_group",
            "priority_order",
            unique=True,
            postgresql_where=text("owner_user_id IS NOT NULL"),
        ),
        Index(
            "uq_fallback_priorities_session_group_order",
            "owner_session_id",
            "role_group",
            "priority_order",
            unique=True,
            postgresql_where=text("owner_session_id IS NOT NULL"),
        ),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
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
    role_group: Mapped[str] = mapped_column(Text(), nullable=False)
    provider_id: Mapped[str] = mapped_column(Text(), nullable=False)
    model_id: Mapped[str] = mapped_column(Text(), nullable=False)
    priority_order: Mapped[int] = mapped_column(Integer(), nullable=False)
    is_enabled: Mapped[bool] = mapped_column(Boolean(), server_default=text("true"), nullable=False)


class ProviderCooldown(Base):
    __tablename__ = "provider_cooldowns"

    provider_id: Mapped[str] = mapped_column(Text(), primary_key=True)
    model_id: Mapped[str] = mapped_column(Text(), primary_key=True)
    scope_key: Mapped[str] = mapped_column(Text(), primary_key=True)
    failure_count: Mapped[int] = mapped_column(Integer(), server_default=text("0"), nullable=False)
    cooldown_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error_code: Mapped[str | None] = mapped_column(Text(), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class ProviderUsageEvent(Base):
    __tablename__ = "provider_usage_events"
    __table_args__ = (
        CheckConstraint(sql_in_check("status", USAGE_EVENT_STATUSES), name="status"),
        Index("ix_provider_usage_events_user_created", "owner_user_id", text("created_at DESC")),
        Index("ix_provider_usage_events_provider_created", "provider_id", text("created_at DESC")),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    owner_user_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    owner_session_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("user_sessions.id", ondelete="SET NULL"),
        nullable=True,
    )
    workspace_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="SET NULL"),
        nullable=True,
    )
    provider_id: Mapped[str] = mapped_column(Text(), nullable=False)
    model_id: Mapped[str] = mapped_column(Text(), nullable=False)
    role: Mapped[str] = mapped_column(Text(), nullable=False)
    is_system_free_tier: Mapped[bool] = mapped_column(
        Boolean(), server_default=text("true"), nullable=False
    )
    status: Mapped[str] = mapped_column(Text(), nullable=False)
    is_failover: Mapped[bool] = mapped_column(
        Boolean(), server_default=text("false"), nullable=False
    )
    input_tokens: Mapped[int] = mapped_column(Integer(), server_default=text("0"), nullable=False)
    output_tokens: Mapped[int] = mapped_column(Integer(), server_default=text("0"), nullable=False)
    estimated_cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 6), nullable=True)
    latency_ms: Mapped[int] = mapped_column(Integer(), server_default=text("0"), nullable=False)
    error_code: Mapped[str | None] = mapped_column(Text(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
