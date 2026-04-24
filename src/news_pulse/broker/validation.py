"""Message validation and schemas."""

from pydantic import BaseModel, Field, field_validator


class SourceFetchRequest(BaseModel):
    """Request to fetch a source."""

    source_id: str = Field(..., min_length=1)
    reason: str = "scheduled"
    trace_id: str | None = None


class RawItemCreatedEvent(BaseModel):
    """Event when raw item is created."""

    raw_item_id: str = Field(..., min_length=1)
    source_id: str = Field(..., min_length=1)
    priority: str = "T2"
    trace_id: str | None = None

    @field_validator("raw_item_id", "source_id")
    @classmethod
    def validate_not_empty(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("ID cannot be empty")
        return v


class ArticleNormalizedEvent(BaseModel):
    """Event when article is normalized."""

    article_id: str = Field(..., min_length=1)
    raw_item_id: str = Field(..., min_length=1)
    source_id: str = Field(..., min_length=1)
    trace_id: str | None = None


class ArticleEnrichedEvent(BaseModel):
    """Event when article is enriched."""

    article_id: str = Field(..., min_length=1)
    trace_id: str | None = None


class ClusterUpdatedEvent(BaseModel):
    """Event when cluster is updated."""

    cluster_id: str = Field(..., min_length=1)
    article_ids: list[str] = Field(default_factory=list)
    trace_id: str | None = None

    @field_validator("article_ids", mode="before")
    @classmethod
    def validate_list(cls, v) -> list:
        if v is None:
            return []
        return v


class ScoreUpdatedEvent(BaseModel):
    """Event when score is updated."""

    target_type: str = Field(..., pattern="^(article|cluster|source)$")
    target_id: str = Field(..., min_length=1)
    score_id: str | None = None
    trace_id: str | None = None


class TrendUpdatedEvent(BaseModel):
    """Event when trend is updated."""

    trend_snapshot_id: str = Field(..., min_length=1)
    scope: str = Field(..., min_length=1)
    key: str = Field(..., min_length=1)
    trace_id: str | None = None


class AlertCreatedEvent(BaseModel):
    """Event when alert is created."""

    alert_id: str = Field(..., min_length=1)
    cluster_id: str | None = None
    trace_id: str | None = None


class AlertDeliveryRequestedEvent(BaseModel):
    """Task event requesting external delivery for an alert."""

    alert_id: str = Field(..., min_length=1)
    trace_id: str | None = None


class AlertDeliveredEvent(BaseModel):
    """Broadcast event after one alert has been sent to channels."""

    alert_id: str = Field(..., min_length=1)
    delivery_ids: list[str] = Field(default_factory=list)
    trace_id: str | None = None


class PipelineErrorEvent(BaseModel):
    """Event when pipeline error occurs."""

    failed_message_id: str = Field(..., min_length=1)
    failed_message_type: str = Field(..., min_length=1)
    error_class: str = Field(..., min_length=1)
    error_message: str = Field(..., min_length=1)
    context: dict = Field(default_factory=dict)
    trace_id: str | None = None


class WorkerHealthRequest(BaseModel):
    """Health check request."""

    worker_name: str


class WorkerHealthResponse(BaseModel):
    """Health check response."""

    worker_name: str
    healthy: bool
    status: str
    uptime_seconds: float
    metrics: dict


TOPIC_VALIDATORS: dict[str, type[BaseModel]] = {
    "source.fetch.requested": SourceFetchRequest,
    "raw.item.created": RawItemCreatedEvent,
    "article.normalized": ArticleNormalizedEvent,
    "article.enriched": ArticleEnrichedEvent,
    "cluster.updated": ClusterUpdatedEvent,
    "score.updated": ScoreUpdatedEvent,
    "trend.updated": TrendUpdatedEvent,
    "alert.created": AlertCreatedEvent,
    "alert.delivery.requested": AlertDeliveryRequestedEvent,
    "alert.delivered": AlertDeliveredEvent,
    "pipeline.error": PipelineErrorEvent,
}


def validate_payload(topic: str, payload: dict) -> BaseModel:
    """Validate payload for a topic."""
    validator = TOPIC_VALIDATORS.get(topic)
    if validator is None:
        return payload

    return validator(**payload)


def validate_or_raise(topic: str, payload: dict) -> None:
    """Validate payload or raise ValueError."""
    validator = TOPIC_VALIDATORS.get(topic)
    if validator:
        validator(**payload)


__all__ = [
    "SourceFetchRequest",
    "RawItemCreatedEvent",
    "ArticleNormalizedEvent",
    "ArticleEnrichedEvent",
    "ClusterUpdatedEvent",
    "ScoreUpdatedEvent",
    "TrendUpdatedEvent",
    "AlertCreatedEvent",
    "AlertDeliveryRequestedEvent",
    "AlertDeliveredEvent",
    "PipelineErrorEvent",
    "validate_payload",
    "validate_or_raise",
    "TOPIC_VALIDATORS",
]
