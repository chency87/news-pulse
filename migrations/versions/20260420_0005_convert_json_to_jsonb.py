"""convert existing JSON columns to JSONB in PostgreSQL

Revision ID: 20260420_0005
Revises: 20260419_0004
Create Date: 2026-04-20 02:00:00.000000
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "20260420_0005"
down_revision = "20260419_0004"
branch_labels = None
depends_on = None

# (table_name, column_name) pairs for all JSON columns that should be JSONB in Postgres
JSON_COLUMNS = [
    ("sources", "tags"),
    ("sources", "config"),
    ("source_health", "cursor"),
    ("source_fetch_attempts", "cursor"),
    ("articles", "authors"),
    ("articles", "media_urls"),
    ("articles", "metadata_json"),
    ("articles", "extraction_warnings"),
    ("enrichment_decisions", "metadata_json"),
    ("entities", "aliases"),
    ("entities", "metadata_json"),
    ("article_entities", "evidence"),
    ("clusters", "topics"),
    ("clusters", "metadata_json"),
    ("osint_scores", "reasons"),
    ("trend_snapshots", "metadata_json"),
    ("alert_rules", "conditions"),
    ("alert_rules", "delivery_channels"),
    ("digest_rules", "emergency_severities"),
    ("digest_rules", "include_topics"),
    ("digest_rules", "delivery_channels"),
    ("digest_runs", "delivery_ids"),
    ("audiences", "quiet_hours"),
    ("audiences", "delivery_channels"),
    ("push_rules", "match_conditions"),
    ("push_rules", "suppression"),
    ("push_rules", "packaging"),
    ("push_rules", "routing"),
    ("push_rules", "monitor"),
    ("push_rules", "escalation"),
    ("push_rules", "audiences"),
    ("push_rules", "delivery_channels"),
    ("push_decisions", "channels"),
    ("push_decisions", "metadata_json"),
    ("alerts", "reasons"),
    ("alerts", "matched_rule_ids"),
    ("pipeline_events", "payload"),
]


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return

    for table_name, column_name in JSON_COLUMNS:
        op.execute(
            f"ALTER TABLE {table_name} ALTER COLUMN {column_name} TYPE JSONB USING {column_name}::JSONB"
        )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return

    for table_name, column_name in JSON_COLUMNS:
        op.execute(
            f"ALTER TABLE {table_name} ALTER COLUMN {column_name} TYPE JSON USING {column_name}::JSON"
        )
