"""add source fetch attempt history

Revision ID: 20260418_0003
Revises: 20260418_0002
Create Date: 2026-04-18 00:03:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260418_0003"
down_revision: str | None = "20260418_0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "source_fetch_attempts",
        sa.Column("source_id", sa.String(length=36), nullable=False),
        sa.Column("trace_id", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=50), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("latency_ms", sa.Integer(), nullable=True),
        sa.Column("item_count", sa.Integer(), nullable=False),
        sa.Column("new_item_count", sa.Integer(), nullable=False),
        sa.Column("error_class", sa.String(length=255), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("cursor", sa.JSON(), nullable=False),
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["source_id"], ["sources.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_source_fetch_attempts_source_id"),
        "source_fetch_attempts",
        ["source_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_source_fetch_attempts_trace_id"),
        "source_fetch_attempts",
        ["trace_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_source_fetch_attempts_trace_id"), table_name="source_fetch_attempts")
    op.drop_index(op.f("ix_source_fetch_attempts_source_id"), table_name="source_fetch_attempts")
    op.drop_table("source_fetch_attempts")
