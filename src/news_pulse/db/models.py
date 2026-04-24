"""Canonical SQLAlchemy data models for News Pulse.

The models are SQLite-compatible today and Postgres-ready for the future. JSON
columns can move to JSONB in Postgres migrations if needed.
"""

from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from news_pulse.db.base import Base, IdMixin, TimestampMixin

# Robust JSON support that uses JSONB in Postgres for indexing and operators,
# while falling back to standard JSON (TEXT in SQLite) for other dialects.
JSON_TYPE = JSON().with_variant(JSONB, "postgresql")


class SourcePlatform(StrEnum):
    RSS = "rss"
    WEB = "web"
    API = "api"
    WEBHOOK = "webhook"
    BLUESKY = "bluesky"
    TELEGRAM = "telegram"
    MASTODON = "mastodon"
    REDDIT = "reddit"
    YOUTUBE = "youtube"
    MANUAL = "manual"


class SourceType(StrEnum):
    OFFICIAL = "official"
    NEWS_ORG = "news-org"
    REPORTER = "reporter"
    OSINT = "osint"
    AGGREGATOR = "aggregator"
    ANALYST = "analyst"
    GROUND = "ground"
    BOT = "bot"


class FetchTier(StrEnum):
    T1 = "T1"
    T2 = "T2"
    T3 = "T3"


class Region(StrEnum):
    US = "us"
    LATAM = "latam"
    MIDDLE_EAST = "middle-east"
    EUROPE_RUSSIA = "europe-russia"
    ASIA = "asia"
    AFRICA = "africa"
    ALL = "all"


class VerificationStatus(StrEnum):
    UNVERIFIED = "unverified"
    MULTIPLE_SOURCES = "multiple-sources"
    CONFIRMED = "confirmed"


class AlertSeverity(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class AlertStatus(StrEnum):
    NEW = "new"
    REVIEWING = "reviewing"
    RELEVANT = "relevant"
    IRRELEVANT = "irrelevant"
    ESCALATED = "escalated"
    RESOLVED = "resolved"


class Source(Base, IdMixin, TimestampMixin):
    __tablename__ = "sources"

    name: Mapped[str] = mapped_column(String(255), nullable=False)
    platform: Mapped[str] = mapped_column(String(50), nullable=False)
    source_type: Mapped[str] = mapped_column(String(50), nullable=False)
    fetch_tier: Mapped[str] = mapped_column(String(10), default=FetchTier.T2.value)
    region: Mapped[str] = mapped_column(String(50), default=Region.ALL.value)
    confidence: Mapped[int] = mapped_column(Integer, default=50)
    url: Mapped[str | None] = mapped_column(Text)
    handle: Mapped[str | None] = mapped_column(String(255))
    feed_url: Mapped[str | None] = mapped_column(Text)
    secret_ref: Mapped[str | None] = mapped_column(String(255))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    baseline_posts_per_day: Mapped[float | None] = mapped_column(Float)
    tags: Mapped[list[str]] = mapped_column(JSON_TYPE, default=list)
    config: Mapped[dict[str, object]] = mapped_column(JSON_TYPE, default=dict)

    health: Mapped["SourceHealth | None"] = relationship(back_populates="source", uselist=False)
    raw_items: Mapped[list["RawItem"]] = relationship(back_populates="source")
    articles: Mapped[list["Article"]] = relationship(back_populates="source")


class SourceHealth(Base, IdMixin, TimestampMixin):
    __tablename__ = "source_health"
    __table_args__ = (UniqueConstraint("source_id", name="uq_source_health_source_id"),)

    source_id: Mapped[str] = mapped_column(ForeignKey("sources.id"), nullable=False)
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_failure_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error_class: Mapped[str | None] = mapped_column(String(255))
    last_error_message: Mapped[str | None] = mapped_column(Text)
    last_latency_ms: Mapped[int | None] = mapped_column(Integer)
    last_item_count: Mapped[int] = mapped_column(Integer, default=0)
    duplicate_rate: Mapped[float | None] = mapped_column(Float)
    cursor: Mapped[dict[str, object]] = mapped_column(JSON_TYPE, default=dict)

    source: Mapped[Source] = relationship(back_populates="health")


class SourceFetchAttempt(Base, IdMixin, TimestampMixin):
    __tablename__ = "source_fetch_attempts"

    source_id: Mapped[str] = mapped_column(ForeignKey("sources.id"), nullable=False, index=True)
    trace_id: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(50), nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    item_count: Mapped[int] = mapped_column(Integer, default=0)
    new_item_count: Mapped[int] = mapped_column(Integer, default=0)
    error_class: Mapped[str | None] = mapped_column(String(255))
    error_message: Mapped[str | None] = mapped_column(Text)
    cursor: Mapped[dict[str, object]] = mapped_column(JSON_TYPE, default=dict)


class RawItem(Base, IdMixin, TimestampMixin):
    __tablename__ = "raw_items"
    __table_args__ = (
        UniqueConstraint("source_id", "external_id", name="uq_raw_source_external"),
        UniqueConstraint("source_id", "content_hash", name="uq_raw_source_hash"),
    )

    source_id: Mapped[str] = mapped_column(ForeignKey("sources.id"), nullable=False)
    external_id: Mapped[str | None] = mapped_column(String(500))
    url: Mapped[str | None] = mapped_column(Text)
    content_hash: Mapped[str] = mapped_column(String(128), nullable=False)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    payload_storage_uri: Mapped[str] = mapped_column(Text, nullable=False)
    payload_content_type: Mapped[str | None] = mapped_column(String(100))
    trace_id: Mapped[str] = mapped_column(String(255), nullable=False)

    source: Mapped[Source] = relationship(back_populates="raw_items")
    article: Mapped["Article | None"] = relationship(back_populates="raw_item", uselist=False)


class Article(Base, IdMixin, TimestampMixin):
    __tablename__ = "articles"
    __table_args__ = (
        UniqueConstraint("raw_item_id", name="uq_article_raw_item"),
        UniqueConstraint("source_id", "canonical_url", name="uq_article_source_canonical_url"),
    )

    raw_item_id: Mapped[str] = mapped_column(ForeignKey("raw_items.id"), nullable=False)
    source_id: Mapped[str] = mapped_column(ForeignKey("sources.id"), nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    content: Mapped[str] = mapped_column(Text, default="")
    summary: Mapped[str | None] = mapped_column(Text)
    url: Mapped[str | None] = mapped_column(Text)
    canonical_url: Mapped[str | None] = mapped_column(Text)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    language: Mapped[str | None] = mapped_column(String(20))
    region: Mapped[str] = mapped_column(String(50), default=Region.ALL.value)
    source_region: Mapped[str | None] = mapped_column(String(50))
    authors: Mapped[list[str]] = mapped_column(JSON_TYPE, default=list)
    media_urls: Mapped[list[str]] = mapped_column(JSON_TYPE, default=list)
    metadata_json: Mapped[dict[str, object]] = mapped_column(JSON_TYPE, default=dict)
    verification_status: Mapped[str] = mapped_column(
        String(50), default=VerificationStatus.UNVERIFIED.value
    )
    extraction_warnings: Mapped[list[str]] = mapped_column(JSON_TYPE, default=list)
    duplicate_of_article_id: Mapped[str | None] = mapped_column(ForeignKey("articles.id"))
    cluster_id: Mapped[str | None] = mapped_column(ForeignKey("clusters.id"))

    raw_item: Mapped[RawItem] = relationship(back_populates="article")
    source: Mapped[Source] = relationship(back_populates="articles")


class EnrichmentDecisionRecord(Base, IdMixin, TimestampMixin):
    __tablename__ = "enrichment_decisions"

    article_id: Mapped[str] = mapped_column(ForeignKey("articles.id"), nullable=False, index=True)
    action: Mapped[str] = mapped_column(String(80), nullable=False)
    allow_summary_llm: Mapped[bool] = mapped_column(Boolean, default=False)
    allow_entity_llm: Mapped[bool] = mapped_column(Boolean, default=False)
    should_fetch_full_content: Mapped[bool] = mapped_column(Boolean, default=False)
    summary_source: Mapped[str] = mapped_column(String(80), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    field: Mapped[str | None] = mapped_column(String(120))
    duplicate_of_article_id: Mapped[str | None] = mapped_column(ForeignKey("articles.id"))
    metadata_json: Mapped[dict[str, object]] = mapped_column(JSON_TYPE, default=dict)


class Entity(Base, IdMixin, TimestampMixin):
    __tablename__ = "entities"
    __table_args__ = (UniqueConstraint("kind", "canonical_name", name="uq_entity_kind_name"),)

    kind: Mapped[str] = mapped_column(String(80), nullable=False)
    canonical_name: Mapped[str] = mapped_column(String(500), nullable=False)
    aliases: Mapped[list[str]] = mapped_column(JSON_TYPE, default=list)
    metadata_json: Mapped[dict[str, object]] = mapped_column(JSON_TYPE, default=dict)


class ArticleEntity(Base, IdMixin):
    __tablename__ = "article_entities"
    __table_args__ = (UniqueConstraint("article_id", "entity_id", name="uq_article_entity"),)

    article_id: Mapped[str] = mapped_column(ForeignKey("articles.id"), nullable=False)
    entity_id: Mapped[str] = mapped_column(ForeignKey("entities.id"), nullable=False)
    confidence: Mapped[float] = mapped_column(Float, default=1.0)
    evidence: Mapped[dict[str, object]] = mapped_column(JSON_TYPE, default=dict)


class Cluster(Base, IdMixin, TimestampMixin):
    __tablename__ = "clusters"

    title: Mapped[str] = mapped_column(Text, nullable=False)
    summary: Mapped[str | None] = mapped_column(Text)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    latest_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    region: Mapped[str] = mapped_column(String(50), default=Region.ALL.value)
    topics: Mapped[list[str]] = mapped_column(JSON_TYPE, default=list)
    source_count: Mapped[int] = mapped_column(Integer, default=0)
    source_diversity: Mapped[int] = mapped_column(Integer, default=0)
    velocity: Mapped[float] = mapped_column(Float, default=0.0)
    severity: Mapped[str] = mapped_column(String(20), default=AlertSeverity.LOW.value)
    confidence: Mapped[float] = mapped_column(Float, default=0.0)
    metadata_json: Mapped[dict[str, object]] = mapped_column(JSON_TYPE, default=dict)


class ClusterArticle(Base, IdMixin):
    __tablename__ = "cluster_articles"
    __table_args__ = (UniqueConstraint("cluster_id", "article_id", name="uq_cluster_article"),)

    cluster_id: Mapped[str] = mapped_column(ForeignKey("clusters.id"), nullable=False)
    article_id: Mapped[str] = mapped_column(ForeignKey("articles.id"), nullable=False)
    similarity_score: Mapped[float | None] = mapped_column(Float)


class OSINTScore(Base, IdMixin, TimestampMixin):
    __tablename__ = "osint_scores"

    target_type: Mapped[str] = mapped_column(String(50), nullable=False)
    target_id: Mapped[str] = mapped_column(String(36), nullable=False)
    source_reliability: Mapped[float] = mapped_column(Float, default=0.0)
    content_quality: Mapped[float] = mapped_column(Float, default=0.0)
    corroboration: Mapped[float] = mapped_column(Float, default=0.0)
    freshness: Mapped[float] = mapped_column(Float, default=0.0)
    risk_penalty: Mapped[float] = mapped_column(Float, default=0.0)
    final_score: Mapped[float] = mapped_column(Float, default=0.0)
    confidence: Mapped[float] = mapped_column(Float, default=0.0)
    reasons: Mapped[list[str]] = mapped_column(JSON_TYPE, default=list)
    model_version: Mapped[str] = mapped_column(String(50), default="v1")


class TrendSnapshot(Base, IdMixin, TimestampMixin):
    __tablename__ = "trend_snapshots"

    scope: Mapped[str] = mapped_column(String(80), nullable=False)
    key: Mapped[str] = mapped_column(String(255), nullable=False)
    window_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    count: Mapped[int] = mapped_column(Integer, default=0)
    baseline: Mapped[float] = mapped_column(Float, default=0.0)
    multiplier: Mapped[float] = mapped_column(Float, default=0.0)
    level: Mapped[str] = mapped_column(String(20), default="normal")
    metadata_json: Mapped[dict[str, object]] = mapped_column(JSON_TYPE, default=dict)


class AlertRule(Base, IdMixin, TimestampMixin):
    __tablename__ = "alert_rules"

    name: Mapped[str] = mapped_column(String(255), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    conditions: Mapped[dict[str, object]] = mapped_column(JSON_TYPE, default=dict)
    suppression_window_minutes: Mapped[int] = mapped_column(Integer, default=60)
    delivery_channels: Mapped[list[str | dict[str, Any]]] = mapped_column(JSON_TYPE, default=list)


class DigestRule(Base, IdMixin, TimestampMixin):
    __tablename__ = "digest_rules"

    name: Mapped[str] = mapped_column(String(255), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    schedule: Mapped[str] = mapped_column(String(120), nullable=False)
    window_minutes: Mapped[int] = mapped_column(Integer, default=720)
    max_items: Mapped[int] = mapped_column(Integer, default=10)
    emergency_severities: Mapped[list[str]] = mapped_column(
        JSON_TYPE,
        default=lambda: [AlertSeverity.HIGH.value, AlertSeverity.CRITICAL.value],
    )
    include_topics: Mapped[list[str]] = mapped_column(JSON_TYPE, default=list)
    min_osint_quality: Mapped[float] = mapped_column(Float, default=0.0)
    delivery_channels: Mapped[list[str | dict[str, Any]]] = mapped_column(JSON_TYPE, default=list)


class DigestRun(Base, IdMixin, TimestampMixin):
    __tablename__ = "digest_runs"
    __table_args__ = (
        UniqueConstraint("digest_rule_id", "scheduled_for", name="uq_digest_rule_scheduled_for"),
    )

    digest_rule_id: Mapped[str] = mapped_column(ForeignKey("digest_rules.id"), nullable=False)
    scheduled_for: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    window_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    window_end: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(50), nullable=False)
    item_count: Mapped[int] = mapped_column(Integer, default=0)
    summary: Mapped[str] = mapped_column(Text, default="")
    delivery_ids: Mapped[list[str]] = mapped_column(JSON_TYPE, default=list)
    last_error: Mapped[str | None] = mapped_column(Text)


class Audience(Base, IdMixin, TimestampMixin):
    __tablename__ = "audiences"

    name: Mapped[str] = mapped_column(String(255), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    quiet_hours: Mapped[dict[str, object]] = mapped_column(JSON_TYPE, default=dict)
    delivery_channels: Mapped[list[str | dict[str, Any]]] = mapped_column(JSON_TYPE, default=list)


class PushRule(Base, IdMixin, TimestampMixin):
    __tablename__ = "push_rules"

    name: Mapped[str] = mapped_column(String(255), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    mode: Mapped[str] = mapped_column(String(50), default="monitor")
    priority: Mapped[str] = mapped_column(String(50), default="normal")
    match_conditions: Mapped[dict[str, object]] = mapped_column(JSON_TYPE, default=dict)
    suppression: Mapped[dict[str, object]] = mapped_column(JSON_TYPE, default=dict)
    packaging: Mapped[dict[str, object]] = mapped_column(JSON_TYPE, default=dict)
    routing: Mapped[dict[str, object]] = mapped_column(JSON_TYPE, default=dict)
    monitor: Mapped[dict[str, object]] = mapped_column(JSON_TYPE, default=dict)
    escalation: Mapped[dict[str, object]] = mapped_column(JSON_TYPE, default=dict)
    audiences: Mapped[list[str]] = mapped_column(JSON_TYPE, default=list)
    delivery_channels: Mapped[list[str | dict[str, Any]]] = mapped_column(JSON_TYPE, default=list)


class PushDecisionRecord(Base, IdMixin, TimestampMixin):
    __tablename__ = "push_decisions"

    candidate_type: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    candidate_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    rule_id: Mapped[str | None] = mapped_column(ForeignKey("push_rules.id"))
    action: Mapped[str] = mapped_column(String(80), nullable=False)
    priority: Mapped[str] = mapped_column(String(80), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    package_template: Mapped[str] = mapped_column(String(120), nullable=False)
    dedupe_key: Mapped[str] = mapped_column(String(120), nullable=False)
    channels: Mapped[list[dict[str, object]]] = mapped_column(JSON_TYPE, default=list)
    metadata_json: Mapped[dict[str, object]] = mapped_column(JSON_TYPE, default=dict)


class Alert(Base, IdMixin, TimestampMixin):
    __tablename__ = "alerts"

    cluster_id: Mapped[str | None] = mapped_column(ForeignKey("clusters.id"))
    title: Mapped[str] = mapped_column(Text, nullable=False)
    summary: Mapped[str] = mapped_column(Text, default="")
    severity: Mapped[str] = mapped_column(String(20), default=AlertSeverity.LOW.value)
    confidence: Mapped[float] = mapped_column(Float, default=0.0)
    osint_quality_score: Mapped[float] = mapped_column(Float, default=0.0)
    reasons: Mapped[list[str]] = mapped_column(JSON_TYPE, default=list)
    matched_rule_ids: Mapped[list[str]] = mapped_column(JSON_TYPE, default=list)
    status: Mapped[str] = mapped_column(String(20), default=AlertStatus.NEW.value)


class AlertArticle(Base, IdMixin):
    __tablename__ = "alert_articles"
    __table_args__ = (UniqueConstraint("alert_id", "article_id", name="uq_alert_article"),)

    alert_id: Mapped[str] = mapped_column(ForeignKey("alerts.id"), nullable=False)
    article_id: Mapped[str] = mapped_column(ForeignKey("articles.id"), nullable=False)


class NotificationDelivery(Base, IdMixin, TimestampMixin):
    __tablename__ = "notification_deliveries"

    alert_id: Mapped[str | None] = mapped_column(ForeignKey("alerts.id"))
    channel: Mapped[str] = mapped_column(String(80), nullable=False)
    destination: Mapped[str | None] = mapped_column(String(500))
    status: Mapped[str] = mapped_column(String(50), nullable=False)
    attempt_count: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str | None] = mapped_column(Text)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PipelineEvent(Base, IdMixin, TimestampMixin):
    __tablename__ = "pipeline_events"

    message_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    message_type: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    trace_id: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(50), nullable=False)
    payload: Mapped[dict[str, object]] = mapped_column(JSON_TYPE, default=dict)
    error: Mapped[str | None] = mapped_column(Text)


class AnalystNote(Base, IdMixin, TimestampMixin):
    __tablename__ = "analyst_notes"

    target_type: Mapped[str] = mapped_column(String(50), nullable=False)
    target_id: Mapped[str] = mapped_column(String(36), nullable=False)
    author_id: Mapped[str | None] = mapped_column(String(255))
    note: Mapped[str] = mapped_column(Text, nullable=False)
