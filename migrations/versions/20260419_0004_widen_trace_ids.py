"""widen persisted trace_id columns

Revision ID: 20260419_0004
Revises: 20260418_0003
Create Date: 2026-04-19 00:04:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260419_0004"
down_revision: str | None = "20260418_0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    _alter_trace_id_width(from_length=64, to_length=255)


def downgrade() -> None:
    _alter_trace_id_width(from_length=255, to_length=64)


def _alter_trace_id_width(*, from_length: int, to_length: int) -> None:
    for table_name in ("raw_items", "source_fetch_attempts", "pipeline_events"):
        with op.batch_alter_table(table_name) as batch_op:
            batch_op.alter_column(
                "trace_id",
                existing_type=sa.String(length=from_length),
                type_=sa.String(length=to_length),
                existing_nullable=False,
            )
