from __future__ import annotations

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from provena.core.config import MAX_HALFVEC_HNSW_DIMS
from provena.db.base import Base, sql_in_check

NORMALIZATION_MODES: tuple[str, ...] = ("native", "l2_manual")


class EmbeddingProfile(Base):
    __tablename__ = "embedding_profiles"
    __table_args__ = (
        UniqueConstraint("id", "dimensions", name="uq_embedding_profiles_id_dimensions"),
        CheckConstraint(
            sql_in_check("normalization_mode", NORMALIZATION_MODES),
            name="normalization_mode",
        ),
        CheckConstraint(
            f"dimensions > 0 AND dimensions <= {MAX_HALFVEC_HNSW_DIMS}",
            name="dimensions_range",
        ),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    provider_id: Mapped[str] = mapped_column(Text(), nullable=False)
    model_id: Mapped[str] = mapped_column(Text(), nullable=False)
    dimensions: Mapped[int] = mapped_column(Integer(), nullable=False)
    normalization_mode: Mapped[str] = mapped_column(Text(), nullable=False)
    space_key: Mapped[str] = mapped_column(Text(), unique=True, nullable=False)
    is_active_default: Mapped[bool] = mapped_column(
        Boolean(), server_default=text("false"), nullable=False
    )


class Workspace(Base):
    __tablename__ = "workspaces"
    __table_args__ = (
        CheckConstraint(
            "(is_demo AND owner_user_id IS NULL AND owner_session_id IS NULL) OR "
            "(NOT is_demo AND num_nonnulls(owner_user_id, owner_session_id) = 1)",
            name="owner_or_demo",
        ),
        Index(
            "uq_workspaces_single_demo",
            "is_demo",
            unique=True,
            postgresql_where=text("is_demo = true"),
        ),
        Index("ix_workspaces_owner_user_id", "owner_user_id"),
        Index("ix_workspaces_owner_session_id", "owner_session_id"),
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
    name: Mapped[str] = mapped_column(Text(), nullable=False)
    description: Mapped[str | None] = mapped_column(Text(), nullable=True)
    is_demo: Mapped[bool] = mapped_column(Boolean(), server_default=text("false"), nullable=False)
    # Nullable so P06 workspace creation stays decoupled from seeded embedding profiles;
    # P13/P14 enforce a bound profile prior to indexing or vector querying.
    embedding_profile_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("embedding_profiles.id", ondelete="RESTRICT"),
        nullable=True,
    )
    reindex_required: Mapped[bool] = mapped_column(
        Boolean(), server_default=text("false"), nullable=False
    )
    demo_corpus_hash: Mapped[str | None] = mapped_column(Text(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
