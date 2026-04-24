"""Pydantic schemas for API requests and responses."""

from datetime import datetime

from pydantic import BaseModel, Field


class SourceResponse(BaseModel):
    id: str
    name: str
    platform: str
    source_type: str
    fetch_tier: str
    region: str
    confidence: int
    enabled: bool
    baseline_posts_per_day: float | None = None


class SourceFetchAttemptResponse(BaseModel):
    id: str
    source_id: str
    trace_id: str
    status: str
    started_at: datetime
    finished_at: datetime
    latency_ms: int | None = None
    item_count: int
    new_item_count: int
    error_class: str | None = None
    error_message: str | None = None


class SourceCreateRequest(BaseModel):
    name: str
    platform: str
    source_type: str
    url: str | None = None
    feed_url: str | None = None
    handle: str | None = None
    region: str = "all"
    confidence: int = 50
    fetch_tier: str = "T2"


class SourceUpdateRequest(BaseModel):
    name: str | None = None
    url: str | None = None
    feed_url: str | None = None
    handle: str | None = None
    region: str | None = None
    confidence: int | None = None
    fetch_tier: str | None = None
    enabled: bool | None = None


class ArticleResponse(BaseModel):
    id: str
    title: str
    summary: str | None = None
    content: str | None = None
    url: str | None = None
    source_id: str
    region: str
    cluster_id: str | None = None
    duplicate_of_article_id: str | None = None
    enrichment_decision: dict[str, object] | None = None
    enrichment_status: dict[str, object] | None = None
    prefilter: dict[str, object] | None = None
    created_at: datetime


class ClusterResponse(BaseModel):
    id: str
    title: str
    summary: str | None = None
    region: str
    topics: list[str]
    source_count: int
    source_diversity: int
    severity: str
    confidence: float


class AlertResponse(BaseModel):
    id: str
    title: str
    summary: str
    severity: str
    confidence: float
    status: str
    created_at: datetime


class AlertStatusUpdate(BaseModel):
    status: str


class TrendSnapshotResponse(BaseModel):
    id: str
    scope: str
    key: str
    count: int
    baseline: float
    multiplier: float
    level: str


class MetricsResponse(BaseModel):
    sources: int
    articles: int
    clusters: int
    trends: int
    alerts: int
    article_counts_by_region: dict[str, int] = Field(default_factory=dict)


class HealthResponse(BaseModel):
    status: str
    environment: str
    storage_mode: str


class ComponentHealthResponse(BaseModel):
    status: str
    detail: str = ""
    metadata: dict[str, object] = Field(default_factory=dict)


class DeepHealthResponse(BaseModel):
    status: str
    components: dict[str, ComponentHealthResponse]


class EnrichmentDecisionResponse(BaseModel):
    id: str
    article_id: str
    action: str
    allow_summary_llm: bool
    allow_entity_llm: bool
    should_fetch_full_content: bool
    summary_source: str
    reason: str
    field: str | None = None
    duplicate_of_article_id: str | None = None
    metadata_json: dict[str, object] = Field(default_factory=dict)
    created_at: datetime


class PushDecisionResponse(BaseModel):
    id: str
    candidate_type: str
    candidate_id: str
    rule_id: str | None = None
    action: str
    priority: str
    reason: str
    package_template: str
    dedupe_key: str
    channels: list[dict[str, object]] = Field(default_factory=list)
    metadata_json: dict[str, object] = Field(default_factory=dict)
    created_at: datetime


__all__ = [
    "SourceResponse",
    "SourceFetchAttemptResponse",
    "SourceCreateRequest",
    "SourceUpdateRequest",
    "ArticleResponse",
    "ClusterResponse",
    "AlertResponse",
    "AlertStatusUpdate",
    "TrendSnapshotResponse",
    "MetricsResponse",
    "HealthResponse",
    "ComponentHealthResponse",
    "DeepHealthResponse",
    "EnrichmentDecisionResponse",
    "PushDecisionResponse",
]
