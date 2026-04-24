"""Message contracts shared by ZeroMQ publishers and consumers."""

from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, Field


def now_iso() -> str:
    return datetime.now(UTC).isoformat()


class MessageEnvelope[PayloadT: BaseModel](BaseModel):
    """Versioned broker message envelope."""

    id: str = Field(default_factory=lambda: str(uuid4()))
    type: str
    version: int = 1
    timestamp: str = Field(default_factory=now_iso)
    trace_id: str = Field(default_factory=lambda: str(uuid4()))
    producer: str
    payload: PayloadT


class FetchSourcePayload(BaseModel):
    source_id: str
    reason: str = "scheduled"


class IngestionEventPayload(BaseModel):
    """Unified event payload for all collection strategies."""

    source_id: str
    raw_item_id: str
    priority: str = "T2"
    external_id: str | None = None
    url: str | None = None
    title: str | None = None
    content_hash: str
    payload_storage_uri: str
    payload_content_type: str
    fetched_at: str
    metadata: dict[str, Any] = Field(default_factory=dict)


class RawItemCreatedPayload(BaseModel):
    raw_item_id: str
    source_id: str
    priority: str = "T2"


class ArticleNormalizedPayload(BaseModel):
    article_id: str
    raw_item_id: str
    source_id: str
    priority: str = "T2"


class ArticleEnrichedPayload(BaseModel):
    article_id: str
    priority: str = "T2"


class ClusterUpdatedPayload(BaseModel):
    cluster_id: str
    article_ids: list[str]


class ScoreUpdatedPayload(BaseModel):
    target_type: str
    target_id: str
    score_id: str


class TrendUpdatedPayload(BaseModel):
    trend_snapshot_id: str
    scope: str
    key: str


class AlertCreatedPayload(BaseModel):
    alert_id: str
    cluster_id: str | None = None


class AlertDeliveryRequestedPayload(BaseModel):
    alert_id: str


class AlertDeliveredPayload(BaseModel):
    alert_id: str
    delivery_ids: list[str] = Field(default_factory=list)


class PipelineErrorPayload(BaseModel):
    failed_message_id: str
    failed_message_type: str
    error_class: str
    error_message: str
    context: dict[str, Any] = Field(default_factory=dict)
