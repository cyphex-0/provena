"""Add demo_rate_limit_buckets for hourly sliding-window Demo rate limits.

Revision ID: 0002_demo_rate_limit_buckets
Revises: 0001_initial_schema
Create Date: 2026-12-22
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import sqlalchemy as sa
from alembic import op

if TYPE_CHECKING:
    from collections.abc import Sequence

revision: str = "0002_demo_rate_limit_buckets"
down_revision: str | None = "0001_initial_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "demo_rate_limit_buckets",
        sa.Column("bucket_type", sa.Text(), nullable=False),
        sa.Column("bucket_key", sa.Text(), nullable=False),
        sa.Column("window_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("hit_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "bucket_type IN ('demo_ip', 'demo_session')",
            name="ck_demo_rate_limit_buckets_bucket_type",
        ),
        sa.CheckConstraint(
            "hit_count >= 0",
            name="ck_demo_rate_limit_buckets_hit_count_non_negative",
        ),
        sa.PrimaryKeyConstraint(
            "bucket_type",
            "bucket_key",
            "window_start",
            name="pk_demo_rate_limit_buckets",
        ),
    )
    op.create_index(
        "ix_demo_rate_limit_buckets_expires_at",
        "demo_rate_limit_buckets",
        ["expires_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_demo_rate_limit_buckets_expires_at", table_name="demo_rate_limit_buckets")
    op.drop_table("demo_rate_limit_buckets")
