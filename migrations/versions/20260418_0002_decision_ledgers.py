"""add decision ledger tables

Revision ID: 20260418_0002
Revises: 20260418_0001
Create Date: 2026-04-18 00:02:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260418_0002"
down_revision: str | None = "20260418_0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "enrichment_decisions",
        sa.Column("article_id", sa.String(length=36), nullable=False),
        sa.Column("action", sa.String(length=80), nullable=False),
        sa.Column("allow_summary_llm", sa.Boolean(), nullable=False),
        sa.Column("allow_entity_llm", sa.Boolean(), nullable=False),
        sa.Column("should_fetch_full_content", sa.Boolean(), nullable=False),
        sa.Column("summary_source", sa.String(length=80), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("field", sa.String(length=120), nullable=True),
        sa.Column("duplicate_of_article_id", sa.String(length=36), nullable=True),
        sa.Column("metadata_json", sa.JSON(), nullable=False),
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["article_id"], ["articles.id"]),
        sa.ForeignKeyConstraint(["duplicate_of_article_id"], ["articles.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_enrichment_decisions_article_id"),
        "enrichment_decisions",
        ["article_id"],
        unique=False,
    )

    op.create_table(
        "push_decisions",
        sa.Column("candidate_type", sa.String(length=50), nullable=False),
        sa.Column("candidate_id", sa.String(length=36), nullable=False),
        sa.Column("rule_id", sa.String(length=36), nullable=True),
        sa.Column("action", sa.String(length=80), nullable=False),
        sa.Column("priority", sa.String(length=80), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("package_template", sa.String(length=120), nullable=False),
        sa.Column("dedupe_key", sa.String(length=120), nullable=False),
        sa.Column("channels", sa.JSON(), nullable=False),
        sa.Column("metadata_json", sa.JSON(), nullable=False),
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["rule_id"], ["push_rules.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_push_decisions_candidate_id"),
        "push_decisions",
        ["candidate_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_push_decisions_candidate_type"),
        "push_decisions",
        ["candidate_type"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_push_decisions_candidate_type"), table_name="push_decisions")
    op.drop_index(op.f("ix_push_decisions_candidate_id"), table_name="push_decisions")
    op.drop_table("push_decisions")
    op.drop_index(
        op.f("ix_enrichment_decisions_article_id"),
        table_name="enrichment_decisions",
    )
    op.drop_table("enrichment_decisions")
