"""Initial News Pulse schema.

Revision ID: 20260418_0001
Revises:
Create Date: 2026-04-18
"""

from collections.abc import Sequence

from alembic import op
from sqlalchemy import Table

import news_pulse.db.models  # noqa: F401
from news_pulse.db.base import Base

revision: str = "20260418_0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create the current MVP schema."""

    Base.metadata.create_all(bind=op.get_bind(), tables=_initial_tables())


def downgrade() -> None:
    """Drop all News Pulse tables in reverse dependency order."""

    Base.metadata.drop_all(bind=op.get_bind(), tables=_initial_tables())


def _initial_tables() -> list[Table]:
    """Return tables that belong to the initial schema revision."""

    post_initial_tables = {
        "enrichment_decisions",
        "push_decisions",
        "source_fetch_attempts",
    }
    return [
        table
        for table in Base.metadata.sorted_tables
        if table.name not in post_initial_tables
    ]
