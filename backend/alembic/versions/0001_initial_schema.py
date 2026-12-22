"""Initial 26-table Provena schema with pgvector halfvec, FTS, pg_trgm, and citext.

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-22
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import HALFVEC
from sqlalchemy.dialects import postgresql

from provena.db.base import build_partial_hnsw_index_ddl
from provena.db.dsn import get_indexed_embedding_dims_from_env

if TYPE_CHECKING:
    from collections.abc import Sequence

revision: str = "0001_initial_schema"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Required PostgreSQL extensions (installed idempotently; kept on downgrade).
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    op.execute("CREATE EXTENSION IF NOT EXISTS citext")

    # 1. users
    op.create_table(
        "users",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("email", postgresql.CITEXT(), nullable=False),
        sa.Column("password_hash", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_users"),
        sa.UniqueConstraint("email", name="uq_users_email"),
    )

    # 2. embedding_profiles
    op.create_table(
        "embedding_profiles",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("provider_id", sa.Text(), nullable=False),
        sa.Column("model_id", sa.Text(), nullable=False),
        sa.Column("dimensions", sa.Integer(), nullable=False),
        sa.Column("normalization_mode", sa.Text(), nullable=False),
        sa.Column("space_key", sa.Text(), nullable=False),
        sa.Column(
            "is_active_default",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "normalization_mode IN ('native', 'l2_manual')",
            name="ck_embedding_profiles_normalization_mode",
        ),
        sa.CheckConstraint(
            "dimensions > 0 AND dimensions <= 4000",
            name="ck_embedding_profiles_dimensions_range",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_embedding_profiles"),
        sa.UniqueConstraint("space_key", name="uq_embedding_profiles_space_key"),
        sa.UniqueConstraint(
            "id",
            "dimensions",
            name="uq_embedding_profiles_id_dimensions",
        ),
    )

    # 3. provider_cooldowns
    op.create_table(
        "provider_cooldowns",
        sa.Column("provider_id", sa.Text(), nullable=False),
        sa.Column("model_id", sa.Text(), nullable=False),
        sa.Column("scope_key", sa.Text(), nullable=False),
        sa.Column("failure_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("cooldown_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error_code", sa.Text(), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint(
            "provider_id",
            "model_id",
            "scope_key",
            name="pk_provider_cooldowns",
        ),
    )

    # 4. quota_usage_daily
    op.create_table(
        "quota_usage_daily",
        sa.Column("usage_date", sa.Date(), nullable=False),
        sa.Column("bucket_type", sa.Text(), nullable=False),
        sa.Column("bucket_key", sa.Text(), nullable=False),
        sa.Column("query_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("token_count", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "bucket_type IN ('demo_global', 'demo_ip', 'demo_session')",
            name="ck_quota_usage_daily_type",
        ),
        sa.PrimaryKeyConstraint(
            "usage_date",
            "bucket_type",
            "bucket_key",
            name="pk_quota_usage_daily",
        ),
    )

    # 5. demo_response_cache
    op.create_table(
        "demo_response_cache",
        sa.Column("cache_key", sa.Text(), nullable=False),
        sa.Column("starter_prompt_id", sa.Text(), nullable=False),
        sa.Column("demo_corpus_hash", sa.Text(), nullable=False),
        sa.Column("payload_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("hit_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("cache_key", name="pk_demo_response_cache"),
    )
    op.create_index("ix_demo_response_cache_expires_at", "demo_response_cache", ["expires_at"])

    # 6. user_sessions
    op.create_table(
        "user_sessions",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("session_token_hash", sa.Text(), nullable=False),
        sa.Column("is_anonymous", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "last_seen_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("ip_hash", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name="fk_user_sessions_user_id_users",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_user_sessions"),
        sa.UniqueConstraint("session_token_hash", name="uq_user_sessions_session_token_hash"),
    )
    op.create_index("ix_user_sessions_expires_at", "user_sessions", ["expires_at"])

    # 7. workspaces
    op.create_table(
        "workspaces",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("owner_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("owner_session_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("is_demo", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("embedding_profile_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "reindex_required",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column("demo_corpus_hash", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(is_demo AND owner_user_id IS NULL AND owner_session_id IS NULL) OR "
            "(NOT is_demo AND num_nonnulls(owner_user_id, owner_session_id) = 1)",
            name="ck_workspaces_owner_or_demo",
        ),
        sa.ForeignKeyConstraint(
            ["embedding_profile_id"],
            ["embedding_profiles.id"],
            name="fk_workspaces_embedding_profile_id_embedding_profiles",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["owner_session_id"],
            ["user_sessions.id"],
            name="fk_workspaces_owner_session_id_user_sessions",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["owner_user_id"],
            ["users.id"],
            name="fk_workspaces_owner_user_id_users",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_workspaces"),
    )
    op.create_index(
        "uq_workspaces_single_demo",
        "workspaces",
        ["is_demo"],
        unique=True,
        postgresql_where=sa.text("is_demo = true"),
    )
    op.create_index("ix_workspaces_owner_user_id", "workspaces", ["owner_user_id"])
    op.create_index("ix_workspaces_owner_session_id", "workspaces", ["owner_session_id"])

    # 8. documents
    op.create_table(
        "documents",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("filename", sa.Text(), nullable=False),
        sa.Column("sanitized_filename", sa.Text(), nullable=False),
        sa.Column("content_sha256", sa.Text(), nullable=False),
        sa.Column("mime_type", sa.Text(), nullable=False),
        sa.Column("doc_type", sa.Text(), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("page_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column(
            "tags",
            postgresql.ARRAY(sa.Text()),
            server_default=sa.text("'{}'::text[]"),
            nullable=False,
        ),
        sa.Column("document_date", sa.Date(), nullable=True),
        sa.Column("document_year", sa.Integer(), nullable=True),
        sa.Column("date_source", sa.Text(), server_default=sa.text("'auto'"), nullable=False),
        sa.Column("version_label", sa.Text(), nullable=True),
        sa.Column("version_group_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("original_storage_key", sa.Text(), nullable=False),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "doc_type IN ('digital', 'scanned', 'mixed', 'image', 'csv', 'markdown', 'text')",
            name="ck_documents_doc_type",
        ),
        sa.CheckConstraint(
            "status IN ('queued', 'triage', 'processing', 'partial', "
            "'pending_vision_limit', 'ready', 'failed', 'cancelled')",
            name="ck_documents_status",
        ),
        sa.CheckConstraint(
            "date_source IN ('auto', 'user')",
            name="ck_documents_date_source",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name="fk_documents_workspace_id_workspaces",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_documents"),
    )
    op.create_index(
        "uq_documents_active_workspace_sha256",
        "documents",
        ["workspace_id", "content_sha256"],
        unique=True,
        postgresql_where=sa.text("status NOT IN ('failed', 'cancelled')"),
    )
    op.create_index("ix_documents_tags", "documents", ["tags"], postgresql_using="gin")
    op.create_index(
        "ix_documents_workspace_status_type",
        "documents",
        ["workspace_id", "status", "doc_type"],
    )
    op.create_index(
        "ix_documents_filename_trgm",
        "documents",
        ["filename"],
        postgresql_using="gin",
        postgresql_ops={"filename": "gin_trgm_ops"},
    )

    # 9. document_relations
    op.create_table(
        "document_relations",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source_document_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("target_document_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("relation_type", sa.Text(), nullable=False),
        sa.Column("created_by", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "source_document_id <> target_document_id",
            name="ck_document_relations_not_self",
        ),
        sa.CheckConstraint(
            "relation_type IN ('supersedes', 'amends', 'references')",
            name="ck_document_relations_relation_type",
        ),
        sa.CheckConstraint(
            "created_by IN ('user', 'auto')",
            name="ck_document_relations_created_by",
        ),
        sa.ForeignKeyConstraint(
            ["source_document_id"],
            ["documents.id"],
            name="fk_document_relations_source_document_id_documents",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["target_document_id"],
            ["documents.id"],
            name="fk_document_relations_target_document_id_documents",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name="fk_document_relations_workspace_id_workspaces",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_document_relations"),
        sa.UniqueConstraint(
            "source_document_id",
            "target_document_id",
            "relation_type",
            name="uq_document_relations_edge",
        ),
    )

    # 10. document_pages
    op.create_table(
        "document_pages",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("document_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("page_number", sa.Integer(), nullable=False),
        sa.Column("extraction_mode", sa.Text(), nullable=True),
        sa.Column("triage_reason", sa.Text(), nullable=True),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("markdown_content", sa.Text(), server_default=sa.text("''"), nullable=False),
        sa.Column("ocr_confidence", sa.Float(), nullable=True),
        sa.Column(
            "low_ocr_confidence",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column("has_tables", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("has_charts", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("render_storage_key", sa.Text(), nullable=True),
        sa.Column("attempt_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "extraction_mode IS NULL OR "
            "extraction_mode IN ('digital', 'vision', 'skipped_blank', 'text_direct')",
            name="ck_document_pages_extraction_mode",
        ),
        sa.CheckConstraint(
            "triage_reason IS NULL OR triage_reason IN "
            "('clean_digital', 'scanned_image', 'dense_table', "
            "'chart_layout', 'bijoy_broken_cmap', 'blank')",
            name="ck_document_pages_triage_reason",
        ),
        sa.CheckConstraint(
            "status IN ('queued', 'processing', 'ready', 'failed', "
            "'pending_vision_limit', 'skipped')",
            name="ck_document_pages_status",
        ),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["documents.id"],
            name="fk_document_pages_document_id_documents",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name="fk_document_pages_workspace_id_workspaces",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_document_pages"),
        sa.UniqueConstraint("document_id", "page_number", name="uq_document_pages_doc_page"),
    )
    op.create_index(
        "ix_document_pages_document_status",
        "document_pages",
        ["document_id", "status"],
    )

    # 11. document_assets
    op.create_table(
        "document_assets",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("document_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("page_number", sa.Integer(), nullable=False),
        sa.Column("asset_type", sa.Text(), nullable=False),
        sa.Column("crop_bbox_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("caption", sa.Text(), nullable=True),
        sa.Column("storage_key", sa.Text(), nullable=False),
        sa.Column("mime_type", sa.Text(), nullable=False),
        sa.Column("byte_size", sa.BigInteger(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "asset_type IN ('page_render', 'chart_crop', 'diagram_crop')",
            name="ck_document_assets_asset_type",
        ),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["documents.id"],
            name="fk_document_assets_document_id_documents",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name="fk_document_assets_workspace_id_workspaces",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_document_assets"),
    )
    op.create_index(
        "ix_document_assets_doc_page_type",
        "document_assets",
        ["document_id", "page_number", "asset_type"],
    )

    # 12. document_chunks
    op.create_table(
        "document_chunks",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("document_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("chunk_index", sa.Integer(), nullable=False),
        sa.Column("primary_page", sa.Integer(), nullable=False),
        sa.Column("page_numbers", postgresql.ARRAY(sa.Integer()), nullable=False),
        sa.Column("table_group_id", sa.Text(), nullable=True),
        sa.Column("section_heading", sa.Text(), nullable=True),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("normalized_text", sa.Text(), nullable=False),
        sa.Column(
            "search_vector",
            postgresql.TSVECTOR(),
            sa.Computed("to_tsvector('simple', coalesce(normalized_text, ''))", persisted=True),
            nullable=False,
        ),
        sa.Column("token_count", sa.Integer(), nullable=False),
        sa.Column(
            "low_ocr_confidence",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column("document_year", sa.Integer(), nullable=True),
        sa.Column(
            "tags",
            postgresql.ARRAY(sa.Text()),
            server_default=sa.text("'{}'::text[]"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["documents.id"],
            name="fk_document_chunks_document_id_documents",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name="fk_document_chunks_workspace_id_workspaces",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_document_chunks"),
    )
    op.create_index(
        "ix_document_chunks_search_vector",
        "document_chunks",
        ["search_vector"],
        postgresql_using="gin",
    )
    op.create_index(
        "ix_document_chunks_normalized_text_trgm",
        "document_chunks",
        ["normalized_text"],
        postgresql_using="gin",
        postgresql_ops={"normalized_text": "gin_trgm_ops"},
    )
    op.create_index(
        "ix_document_chunks_workspace_document",
        "document_chunks",
        ["workspace_id", "document_id"],
    )
    op.create_index(
        "ix_document_chunks_tags",
        "document_chunks",
        ["tags"],
        postgresql_using="gin",
    )

    # 13. chunk_embeddings (NO created_at column — preserves 5 tuples/page at 768 dims!)
    op.create_table(
        "chunk_embeddings",
        sa.Column("chunk_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("embedding_profile_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("embedding_dim", sa.Integer(), nullable=False),
        sa.Column("embedding", HALFVEC(), nullable=False),
        sa.CheckConstraint(
            "vector_dims(embedding) = embedding_dim",
            name="ck_chunk_embeddings_embedding_dim_match",
        ),
        sa.CheckConstraint(
            "embedding_dim > 0 AND embedding_dim <= 4000",
            name="ck_chunk_embeddings_embedding_dim_range",
        ),
        sa.ForeignKeyConstraint(
            ["chunk_id"],
            ["document_chunks.id"],
            name="fk_chunk_embeddings_chunk_id_document_chunks",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["embedding_profile_id", "embedding_dim"],
            ["embedding_profiles.id", "embedding_profiles.dimensions"],
            name="fk_chunk_embeddings_profile_dim",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name="fk_chunk_embeddings_workspace_id_workspaces",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "chunk_id",
            "embedding_profile_id",
            name="pk_chunk_embeddings",
        ),
    )
    op.create_index(
        "ix_chunk_embeddings_workspace_profile_dim",
        "chunk_embeddings",
        ["workspace_id", "embedding_profile_id", "embedding_dim"],
    )
    for dim in get_indexed_embedding_dims_from_env():
        op.execute(build_partial_hnsw_index_ddl(dim))

    # 14. conversations
    op.create_table(
        "conversations",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("owner_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("owner_session_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("title_source", sa.Text(), server_default=sa.text("'auto'"), nullable=False),
        sa.Column("scope_mode", sa.Text(), server_default=sa.text("'all'"), nullable=False),
        sa.Column(
            "scope_document_ids",
            postgresql.ARRAY(postgresql.UUID(as_uuid=True)),
            server_default=sa.text("'{}'::uuid[]"),
            nullable=False,
        ),
        sa.Column(
            "scope_tags",
            postgresql.ARRAY(sa.Text()),
            server_default=sa.text("'{}'::text[]"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "num_nonnulls(owner_user_id, owner_session_id) = 1",
            name="ck_conversations_single_owner",
        ),
        sa.CheckConstraint(
            "title_source IN ('auto', 'user')",
            name="ck_conversations_title_source",
        ),
        sa.CheckConstraint(
            "scope_mode IN ('all', 'documents', 'tags')",
            name="ck_conversations_scope_mode",
        ),
        sa.ForeignKeyConstraint(
            ["owner_session_id"],
            ["user_sessions.id"],
            name="fk_conversations_owner_session_id_user_sessions",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["owner_user_id"],
            ["users.id"],
            name="fk_conversations_owner_user_id_users",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name="fk_conversations_workspace_id_workspaces",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_conversations"),
    )
    op.create_index(
        "ix_conversations_owner_updated",
        "conversations",
        ["workspace_id", "owner_user_id", "owner_session_id", sa.text("updated_at DESC")],
    )

    # 15. messages
    op.create_table(
        "messages",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("conversation_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("role", sa.Text(), nullable=False),
        sa.Column("content_markdown", sa.Text(), server_default=sa.text("''"), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("confidence", sa.Text(), nullable=True),
        sa.Column(
            "cross_checked_doc_count",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column("conflict_status", sa.Text(), server_default=sa.text("'none'"), nullable=False),
        sa.Column("conflict_summary_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("abstained", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("is_cached_demo", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("pipeline_mode", sa.Text(), server_default=sa.text("'provena'"), nullable=False),
        sa.Column("provider_id", sa.Text(), nullable=True),
        sa.Column("model_id", sa.Text(), nullable=True),
        sa.Column("latency_ms", sa.Integer(), nullable=True),
        sa.Column("input_tokens", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("output_tokens", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("estimated_cost_usd", sa.Numeric(12, 6), nullable=True),
        sa.Column(
            "failover_events_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("role IN ('user', 'assistant')", name="ck_messages_role"),
        sa.CheckConstraint(
            "status IN ('streaming', 'complete', 'stopped', 'error')",
            name="ck_messages_status",
        ),
        sa.CheckConstraint(
            "confidence IS NULL OR confidence IN ('high', 'medium', 'not_found')",
            name="ck_messages_confidence",
        ),
        sa.CheckConstraint(
            "conflict_status IN ('none', 'update_detected', 'unresolved_conflict')",
            name="ck_messages_conflict_status",
        ),
        sa.CheckConstraint(
            "pipeline_mode IN ('provena', 'basic_baseline')",
            name="ck_messages_pipeline_mode",
        ),
        sa.ForeignKeyConstraint(
            ["conversation_id"],
            ["conversations.id"],
            name="fk_messages_conversation_id_conversations",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_messages"),
    )
    op.create_index(
        "ix_messages_conversation_created",
        "messages",
        ["conversation_id", sa.text("created_at ASC")],
    )

    # 16. message_citations
    op.create_table(
        "message_citations",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("message_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("citation_key", sa.Text(), nullable=False),
        sa.Column("document_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("document_filename", sa.Text(), nullable=False),
        sa.Column("chunk_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("primary_page", sa.Integer(), nullable=False),
        sa.Column("page_numbers", postgresql.ARRAY(sa.Integer()), nullable=False),
        sa.Column("section_heading", sa.Text(), nullable=True),
        sa.Column("excerpt", sa.Text(), nullable=False),
        sa.Column(
            "low_ocr_confidence",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column("verified", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.ForeignKeyConstraint(
            ["chunk_id"],
            ["document_chunks.id"],
            name="fk_message_citations_chunk_id_document_chunks",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["documents.id"],
            name="fk_message_citations_document_id_documents",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["message_id"],
            ["messages.id"],
            name="fk_message_citations_message_id_messages",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_message_citations"),
    )
    op.create_index("ix_message_citations_message_id", "message_citations", ["message_id"])

    # 17. trace_steps
    op.create_table(
        "trace_steps",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("message_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("step_order", sa.Integer(), nullable=False),
        sa.Column("step_type", sa.Text(), nullable=False),
        sa.Column("label", sa.Text(), nullable=False),
        sa.Column("input_summary_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("output_summary_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column(
            "referenced_files",
            postgresql.ARRAY(sa.Text()),
            server_default=sa.text("'{}'::text[]"),
            nullable=False,
        ),
        sa.Column("retrieved_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("kept_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("duration_ms", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "step_type IN ('classify', 'followup_resolve', 'decompose', 'search_hop', "
            "'rerank', 'conflict_check', 'self_grade', 'rewrite', 'synthesize', "
            "'verify_citations', 'failover')",
            name="ck_trace_steps_step_type",
        ),
        sa.CheckConstraint(
            "status IN ('running', 'ok', 'skipped', 'warning', 'error')",
            name="ck_trace_steps_status",
        ),
        sa.ForeignKeyConstraint(
            ["message_id"],
            ["messages.id"],
            name="fk_trace_steps_message_id_messages",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_trace_steps"),
        sa.UniqueConstraint("message_id", "step_order", name="uq_trace_steps_message_order"),
    )

    # 18. provider_credentials
    op.create_table(
        "provider_credentials",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("owner_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("owner_session_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("provider_id", sa.Text(), nullable=False),
        sa.Column("custom_base_url", sa.Text(), nullable=True),
        sa.Column("encrypted_dek", sa.LargeBinary(), nullable=False),
        sa.Column("dek_nonce", sa.LargeBinary(), nullable=False),
        sa.Column("encrypted_secret", sa.LargeBinary(), nullable=False),
        sa.Column("secret_nonce", sa.LargeBinary(), nullable=False),
        sa.Column("kek_version", sa.Text(), nullable=False),
        sa.Column("hmac_fingerprint", sa.Text(), nullable=False),
        sa.Column("key_last4", sa.Text(), nullable=False),
        sa.Column("key_prefix_hint", sa.Text(), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column(
            "data_collection_deny",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column("last_test_status", sa.Text(), nullable=True),
        sa.Column("last_test_latency_ms", sa.Integer(), nullable=True),
        sa.Column("last_test_error", sa.Text(), nullable=True),
        sa.Column("last_tested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "num_nonnulls(owner_user_id, owner_session_id) = 1",
            name="ck_provider_credentials_single_owner",
        ),
        sa.ForeignKeyConstraint(
            ["owner_session_id"],
            ["user_sessions.id"],
            name="fk_provider_credentials_owner_session_id_user_sessions",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["owner_user_id"],
            ["users.id"],
            name="fk_provider_credentials_owner_user_id_users",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_provider_credentials"),
    )
    op.create_index(
        "uq_provider_credentials_user_provider",
        "provider_credentials",
        ["owner_user_id", "provider_id"],
        unique=True,
        postgresql_where=sa.text("owner_user_id IS NOT NULL"),
    )
    op.create_index(
        "uq_provider_credentials_session_provider",
        "provider_credentials",
        ["owner_session_id", "provider_id"],
        unique=True,
        postgresql_where=sa.text("owner_session_id IS NOT NULL"),
    )

    # 19. routing_configs
    op.create_table(
        "routing_configs",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("owner_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("owner_session_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("role", sa.Text(), nullable=False),
        sa.Column("provider_id", sa.Text(), nullable=False),
        sa.Column("model_id", sa.Text(), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "num_nonnulls(owner_user_id, owner_session_id) = 1",
            name="ck_routing_configs_single_owner",
        ),
        sa.CheckConstraint(
            "role IN ('vision_parser', 'fast_router', 'final_synthesizer', "
            "'embedding', 'reranker', 'eval_judge')",
            name="ck_routing_configs_role",
        ),
        sa.ForeignKeyConstraint(
            ["owner_session_id"],
            ["user_sessions.id"],
            name="fk_routing_configs_owner_session_id_user_sessions",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["owner_user_id"],
            ["users.id"],
            name="fk_routing_configs_owner_user_id_users",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_routing_configs"),
    )
    op.create_index(
        "uq_routing_configs_user_role",
        "routing_configs",
        ["owner_user_id", "role"],
        unique=True,
        postgresql_where=sa.text("owner_user_id IS NOT NULL"),
    )
    op.create_index(
        "uq_routing_configs_session_role",
        "routing_configs",
        ["owner_session_id", "role"],
        unique=True,
        postgresql_where=sa.text("owner_session_id IS NOT NULL"),
    )

    # 20. fallback_priorities
    op.create_table(
        "fallback_priorities",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("owner_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("owner_session_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("role_group", sa.Text(), nullable=False),
        sa.Column("provider_id", sa.Text(), nullable=False),
        sa.Column("model_id", sa.Text(), nullable=False),
        sa.Column("priority_order", sa.Integer(), nullable=False),
        sa.Column("is_enabled", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.CheckConstraint(
            "num_nonnulls(owner_user_id, owner_session_id) = 1",
            name="ck_fallback_priorities_single_owner",
        ),
        sa.CheckConstraint(
            "role_group IN ('llm', 'vision', 'embedding', 'reranker')",
            name="ck_fallback_priorities_role_group",
        ),
        sa.ForeignKeyConstraint(
            ["owner_session_id"],
            ["user_sessions.id"],
            name="fk_fallback_priorities_owner_session_id_user_sessions",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["owner_user_id"],
            ["users.id"],
            name="fk_fallback_priorities_owner_user_id_users",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_fallback_priorities"),
    )
    op.create_index(
        "uq_fallback_priorities_user_group_order",
        "fallback_priorities",
        ["owner_user_id", "role_group", "priority_order"],
        unique=True,
        postgresql_where=sa.text("owner_user_id IS NOT NULL"),
    )
    op.create_index(
        "uq_fallback_priorities_session_group_order",
        "fallback_priorities",
        ["owner_session_id", "role_group", "priority_order"],
        unique=True,
        postgresql_where=sa.text("owner_session_id IS NOT NULL"),
    )

    # 21. provider_usage_events
    op.create_table(
        "provider_usage_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("owner_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("owner_session_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("provider_id", sa.Text(), nullable=False),
        sa.Column("model_id", sa.Text(), nullable=False),
        sa.Column("role", sa.Text(), nullable=False),
        sa.Column(
            "is_system_free_tier",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("is_failover", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("input_tokens", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("output_tokens", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("estimated_cost_usd", sa.Numeric(12, 6), nullable=True),
        sa.Column("latency_ms", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('ok', 'rate_limited', 'error', 'failover_skipped')",
            name="ck_provider_usage_events_status",
        ),
        sa.ForeignKeyConstraint(
            ["owner_session_id"],
            ["user_sessions.id"],
            name="fk_provider_usage_events_owner_session_id_user_sessions",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["owner_user_id"],
            ["users.id"],
            name="fk_provider_usage_events_owner_user_id_users",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name="fk_provider_usage_events_workspace_id_workspaces",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_provider_usage_events"),
    )
    op.create_index(
        "ix_provider_usage_events_user_created",
        "provider_usage_events",
        ["owner_user_id", sa.text("created_at DESC")],
    )
    op.create_index(
        "ix_provider_usage_events_provider_created",
        "provider_usage_events",
        ["provider_id", sa.text("created_at DESC")],
    )

    # 22. eval_datasets
    op.create_table(
        "eval_datasets",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("is_seeded_demo", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name="fk_eval_datasets_workspace_id_workspaces",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_eval_datasets"),
    )
    op.create_index("ix_eval_datasets_workspace_id", "eval_datasets", ["workspace_id"])

    # 23. eval_cases
    op.create_table(
        "eval_cases",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("dataset_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("case_code", sa.Text(), nullable=False),
        sa.Column("category", sa.Text(), nullable=False),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("expected_answer", sa.Text(), nullable=False),
        sa.Column(
            "expected_sources_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("should_abstain", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "category IN ('single_doc', 'multi_doc_cross_check', 'scanned_table', 'unanswerable')",
            name="ck_eval_cases_category",
        ),
        sa.ForeignKeyConstraint(
            ["dataset_id"],
            ["eval_datasets.id"],
            name="fk_eval_cases_dataset_id_eval_datasets",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_eval_cases"),
        sa.UniqueConstraint("dataset_id", "case_code", name="uq_eval_cases_dataset_code"),
    )

    # 24. eval_runs
    op.create_table(
        "eval_runs",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("dataset_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("pipeline_mode", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("pacing_delay_ms", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("judge_provider_id", sa.Text(), nullable=True),
        sa.Column("judge_model_id", sa.Text(), nullable=True),
        sa.Column("total_cases", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("completed_cases", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("avg_retrieval_recall", sa.Float(), nullable=True),
        sa.Column("avg_faithfulness", sa.Float(), nullable=True),
        sa.Column("avg_answer_correctness", sa.Float(), nullable=True),
        sa.Column("abstain_accuracy", sa.Float(), nullable=True),
        sa.Column("avg_inference_latency_ms", sa.Float(), nullable=True),
        sa.Column("avg_pacing_delay_ms", sa.Float(), nullable=True),
        sa.Column(
            "total_cost_usd",
            sa.Numeric(12, 6),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error_summary", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "pipeline_mode IN ('provena', 'basic_baseline')",
            name="ck_eval_runs_pipeline_mode",
        ),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'paused_rate_limit', "
            "'completed', 'failed', 'cancelled')",
            name="ck_eval_runs_status",
        ),
        sa.ForeignKeyConstraint(
            ["dataset_id"],
            ["eval_datasets.id"],
            name="fk_eval_runs_dataset_id_eval_datasets",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name="fk_eval_runs_workspace_id_workspaces",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_eval_runs"),
    )
    op.create_index(
        "ix_eval_runs_dataset_created",
        "eval_runs",
        ["dataset_id", sa.text("created_at DESC")],
    )

    # 25. eval_results
    op.create_table(
        "eval_results",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("case_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("actual_answer", sa.Text(), nullable=True),
        sa.Column("abstained", sa.Boolean(), nullable=True),
        sa.Column("confidence", sa.Text(), nullable=True),
        sa.Column(
            "retrieved_sources_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "trace_snapshot_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("retrieval_recall", sa.Float(), nullable=True),
        sa.Column("citation_hit_rate", sa.Float(), nullable=True),
        sa.Column("faithfulness", sa.Float(), nullable=True),
        sa.Column("answer_correctness", sa.Float(), nullable=True),
        sa.Column("abstain_correct", sa.Boolean(), nullable=True),
        sa.Column("inference_latency_ms", sa.Integer(), nullable=True),
        sa.Column("pacing_delay_ms", sa.Integer(), nullable=True),
        sa.Column("judge_latency_ms", sa.Integer(), nullable=True),
        sa.Column("estimated_cost_usd", sa.Numeric(12, 6), nullable=True),
        sa.Column("judge_rationale", sa.Text(), nullable=True),
        sa.Column("root_cause_tag", sa.Text(), server_default=sa.text("'none'"), nullable=False),
        sa.Column("root_cause_note", sa.Text(), nullable=True),
        sa.Column("attempt_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'passed', 'needs_review', 'failed', 'error')",
            name="ck_eval_results_status",
        ),
        sa.CheckConstraint(
            "root_cause_tag IN ('none', 'ingestion', 'retrieval', 'reasoning', 'hallucination')",
            name="ck_eval_results_root_cause_tag",
        ),
        sa.ForeignKeyConstraint(
            ["case_id"],
            ["eval_cases.id"],
            name="fk_eval_results_case_id_eval_cases",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["eval_runs.id"],
            name="fk_eval_results_run_id_eval_runs",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_eval_results"),
        sa.UniqueConstraint("run_id", "case_id", name="uq_eval_results_run_case"),
    )
    op.create_index("ix_eval_results_run_status", "eval_results", ["run_id", "status"])

    # 26. background_jobs
    op.create_table(
        "background_jobs",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("job_type", sa.Text(), nullable=False),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("target_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "payload_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("lease_owner", sa.Text(), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("next_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "progress_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("max_attempts", sa.Integer(), server_default=sa.text("3"), nullable=False),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "job_type IN ('ingest_document', 'continue_vision', 'reindex_workspace', 'run_eval')",
            name="ck_background_jobs_job_type",
        ),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed', 'cancelled')",
            name="ck_background_jobs_status",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name="fk_background_jobs_workspace_id_workspaces",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_background_jobs"),
    )
    op.create_index(
        "ix_background_jobs_claim",
        "background_jobs",
        ["status", "next_run_at", "lease_expires_at"],
    )
    op.create_index("ix_background_jobs_target_id", "background_jobs", ["target_id"])


def downgrade() -> None:
    # Drop all 26 tables in strict reverse FK order; dependent indexes/constraints drop automatically.
    # Extensions (vector, pg_trgm, citext) are intentionally left installed for shared-DB safety.
    op.drop_table("background_jobs")
    op.drop_table("eval_results")
    op.drop_table("eval_runs")
    op.drop_table("eval_cases")
    op.drop_table("eval_datasets")
    op.drop_table("provider_usage_events")
    op.drop_table("fallback_priorities")
    op.drop_table("routing_configs")
    op.drop_table("provider_credentials")
    op.drop_table("trace_steps")
    op.drop_table("message_citations")
    op.drop_table("messages")
    op.drop_table("conversations")
    op.drop_table("chunk_embeddings")
    op.drop_table("document_chunks")
    op.drop_table("document_assets")
    op.drop_table("document_pages")
    op.drop_table("document_relations")
    op.drop_table("documents")
    op.drop_table("workspaces")
    op.drop_table("user_sessions")
    op.drop_table("demo_response_cache")
    op.drop_table("quota_usage_daily")
    op.drop_table("provider_cooldowns")
    op.drop_table("embedding_profiles")
    op.drop_table("users")
