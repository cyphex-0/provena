from __future__ import annotations

from datetime import date, datetime
from typing import Any
from uuid import UUID, uuid4

from pgvector.sqlalchemy import HALFVEC
from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Computed,
    Date,
    DateTime,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TSVECTOR
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from provena.core.config import DEFAULT_INDEXED_EMBEDDING_DIMS, MAX_HALFVEC_HNSW_DIMS
from provena.db.base import Base, hnsw_index_name, sql_in_check

DOC_TYPES: tuple[str, ...] = ("digital", "scanned", "mixed", "image", "csv", "markdown", "text")
DOCUMENT_STATUSES: tuple[str, ...] = (
    "queued",
    "triage",
    "processing",
    "partial",
    "pending_vision_limit",
    "ready",
    "failed",
    "cancelled",
)
DATE_SOURCES: tuple[str, ...] = ("auto", "user")
RELATION_TYPES: tuple[str, ...] = ("supersedes", "amends", "references")
RELATION_CREATORS: tuple[str, ...] = ("user", "auto")
EXTRACTION_MODES: tuple[str, ...] = ("digital", "vision", "skipped_blank", "text_direct")
TRIAGE_REASONS: tuple[str, ...] = (
    "clean_digital",
    "scanned_image",
    "dense_table",
    "chart_layout",
    "bijoy_broken_cmap",
    "blank",
)
PAGE_STATUSES: tuple[str, ...] = (
    "queued",
    "processing",
    "ready",
    "failed",
    "pending_vision_limit",
    "skipped",
)
ASSET_TYPES: tuple[str, ...] = ("page_render", "chart_crop", "diagram_crop")


class Document(Base):
    __tablename__ = "documents"
    __table_args__ = (
        CheckConstraint(sql_in_check("doc_type", DOC_TYPES), name="doc_type"),
        CheckConstraint(sql_in_check("status", DOCUMENT_STATUSES), name="status"),
        CheckConstraint(sql_in_check("date_source", DATE_SOURCES), name="date_source"),
        Index(
            "uq_documents_active_workspace_sha256",
            "workspace_id",
            "content_sha256",
            unique=True,
            postgresql_where=text("status NOT IN ('failed', 'cancelled')"),
        ),
        Index("ix_documents_tags", "tags", postgresql_using="gin"),
        Index("ix_documents_workspace_status_type", "workspace_id", "status", "doc_type"),
        Index(
            "ix_documents_filename_trgm",
            "filename",
            postgresql_using="gin",
            postgresql_ops={"filename": "gin_trgm_ops"},
        ),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    workspace_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
    )
    filename: Mapped[str] = mapped_column(Text(), nullable=False)
    sanitized_filename: Mapped[str] = mapped_column(Text(), nullable=False)
    content_sha256: Mapped[str] = mapped_column(Text(), nullable=False)
    mime_type: Mapped[str] = mapped_column(Text(), nullable=False)
    doc_type: Mapped[str] = mapped_column(Text(), nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger(), nullable=False)
    page_count: Mapped[int] = mapped_column(Integer(), server_default=text("0"), nullable=False)
    status: Mapped[str] = mapped_column(Text(), nullable=False)
    tags: Mapped[list[str]] = mapped_column(
        ARRAY(Text()), server_default=text("'{}'::text[]"), nullable=False
    )
    document_date: Mapped[date | None] = mapped_column(Date(), nullable=True)
    document_year: Mapped[int | None] = mapped_column(Integer(), nullable=True)
    date_source: Mapped[str] = mapped_column(Text(), server_default=text("'auto'"), nullable=False)
    version_label: Mapped[str | None] = mapped_column(Text(), nullable=True)
    version_group_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    original_storage_key: Mapped[str] = mapped_column(Text(), nullable=False)
    error_code: Mapped[str | None] = mapped_column(Text(), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class DocumentRelation(Base):
    __tablename__ = "document_relations"
    __table_args__ = (
        CheckConstraint("source_document_id <> target_document_id", name="not_self"),
        CheckConstraint(sql_in_check("relation_type", RELATION_TYPES), name="relation_type"),
        CheckConstraint(sql_in_check("created_by", RELATION_CREATORS), name="created_by"),
        UniqueConstraint(
            "source_document_id",
            "target_document_id",
            "relation_type",
            name="uq_document_relations_edge",
        ),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    workspace_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
    )
    source_document_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("documents.id", ondelete="CASCADE"),
        nullable=False,
    )
    target_document_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("documents.id", ondelete="CASCADE"),
        nullable=False,
    )
    relation_type: Mapped[str] = mapped_column(Text(), nullable=False)
    created_by: Mapped[str] = mapped_column(Text(), nullable=False)


class DocumentPage(Base):
    __tablename__ = "document_pages"
    __table_args__ = (
        CheckConstraint(
            sql_in_check("extraction_mode", EXTRACTION_MODES, nullable=True),
            name="extraction_mode",
        ),
        CheckConstraint(
            sql_in_check("triage_reason", TRIAGE_REASONS, nullable=True),
            name="triage_reason",
        ),
        CheckConstraint(sql_in_check("status", PAGE_STATUSES), name="status"),
        UniqueConstraint("document_id", "page_number", name="uq_document_pages_doc_page"),
        Index("ix_document_pages_document_status", "document_id", "status"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    workspace_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
    )
    document_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("documents.id", ondelete="CASCADE"),
        nullable=False,
    )
    page_number: Mapped[int] = mapped_column(Integer(), nullable=False)
    extraction_mode: Mapped[str | None] = mapped_column(Text(), nullable=True)
    triage_reason: Mapped[str | None] = mapped_column(Text(), nullable=True)
    status: Mapped[str] = mapped_column(Text(), nullable=False)
    markdown_content: Mapped[str] = mapped_column(Text(), server_default=text("''"), nullable=False)
    ocr_confidence: Mapped[float | None] = mapped_column(Float(), nullable=True)
    low_ocr_confidence: Mapped[bool] = mapped_column(
        Boolean(), server_default=text("false"), nullable=False
    )
    has_tables: Mapped[bool] = mapped_column(
        Boolean(), server_default=text("false"), nullable=False
    )
    has_charts: Mapped[bool] = mapped_column(
        Boolean(), server_default=text("false"), nullable=False
    )
    render_storage_key: Mapped[str | None] = mapped_column(Text(), nullable=True)
    attempt_count: Mapped[int] = mapped_column(Integer(), server_default=text("0"), nullable=False)
    last_error: Mapped[str | None] = mapped_column(Text(), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class DocumentAsset(Base):
    __tablename__ = "document_assets"
    __table_args__ = (
        CheckConstraint(sql_in_check("asset_type", ASSET_TYPES), name="asset_type"),
        Index("ix_document_assets_doc_page_type", "document_id", "page_number", "asset_type"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    workspace_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
    )
    document_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("documents.id", ondelete="CASCADE"),
        nullable=False,
    )
    page_number: Mapped[int] = mapped_column(Integer(), nullable=False)
    asset_type: Mapped[str] = mapped_column(Text(), nullable=False)
    crop_bbox_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB(), nullable=True)
    caption: Mapped[str | None] = mapped_column(Text(), nullable=True)
    storage_key: Mapped[str] = mapped_column(Text(), nullable=False)
    mime_type: Mapped[str] = mapped_column(Text(), nullable=False)
    byte_size: Mapped[int] = mapped_column(BigInteger(), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class DocumentChunk(Base):
    __tablename__ = "document_chunks"
    __table_args__ = (
        Index("ix_document_chunks_search_vector", "search_vector", postgresql_using="gin"),
        Index(
            "ix_document_chunks_normalized_text_trgm",
            "normalized_text",
            postgresql_using="gin",
            postgresql_ops={"normalized_text": "gin_trgm_ops"},
        ),
        Index("ix_document_chunks_workspace_document", "workspace_id", "document_id"),
        Index("ix_document_chunks_tags", "tags", postgresql_using="gin"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    workspace_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
    )
    document_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("documents.id", ondelete="CASCADE"),
        nullable=False,
    )
    chunk_index: Mapped[int] = mapped_column(Integer(), nullable=False)
    primary_page: Mapped[int] = mapped_column(Integer(), nullable=False)
    page_numbers: Mapped[list[int]] = mapped_column(ARRAY(Integer()), nullable=False)
    table_group_id: Mapped[str | None] = mapped_column(Text(), nullable=True)
    section_heading: Mapped[str | None] = mapped_column(Text(), nullable=True)
    content: Mapped[str] = mapped_column(Text(), nullable=False)
    normalized_text: Mapped[str] = mapped_column(Text(), nullable=False)
    search_vector: Mapped[str] = mapped_column(
        TSVECTOR(),
        Computed("to_tsvector('simple', coalesce(normalized_text, ''))", persisted=True),
        nullable=False,
    )
    token_count: Mapped[int] = mapped_column(Integer(), nullable=False)
    low_ocr_confidence: Mapped[bool] = mapped_column(
        Boolean(), server_default=text("false"), nullable=False
    )
    document_year: Mapped[int | None] = mapped_column(Integer(), nullable=True)
    tags: Mapped[list[str]] = mapped_column(
        ARRAY(Text()), server_default=text("'{}'::text[]"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class ChunkEmbedding(Base):
    """Dedicated narrow vector child table (NO created_at to preserve 5 tuples/page at 768 dims)."""

    __tablename__ = "chunk_embeddings"
    __table_args__ = (
        ForeignKeyConstraint(
            ["embedding_profile_id", "embedding_dim"],
            ["embedding_profiles.id", "embedding_profiles.dimensions"],
            name="fk_chunk_embeddings_profile_dim",
            ondelete="RESTRICT",
        ),
        CheckConstraint("vector_dims(embedding) = embedding_dim", name="embedding_dim_match"),
        CheckConstraint(
            f"embedding_dim > 0 AND embedding_dim <= {MAX_HALFVEC_HNSW_DIMS}",
            name="embedding_dim_range",
        ),
        Index(
            "ix_chunk_embeddings_workspace_profile_dim",
            "workspace_id",
            "embedding_profile_id",
            "embedding_dim",
        ),
        *(
            Index(
                hnsw_index_name(dim),
                text(f"(embedding::halfvec({dim})) halfvec_cosine_ops"),
                postgresql_using="hnsw",
                postgresql_where=text(f"embedding_dim = {dim}"),
            )
            for dim in DEFAULT_INDEXED_EMBEDDING_DIMS
        ),
    )

    # Exact column order preserves 4-byte alignment (1628 B/row incl. lineptr -> 5 rows/8KB page).
    chunk_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("document_chunks.id", ondelete="CASCADE"),
        primary_key=True,
    )
    embedding_profile_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    workspace_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
    )
    embedding_dim: Mapped[int] = mapped_column(Integer(), nullable=False)
    embedding: Mapped[list[float]] = mapped_column(HALFVEC(), nullable=False)
