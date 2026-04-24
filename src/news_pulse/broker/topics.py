"""Broker topic names."""

class Topics:
    """Event topic names."""

    SOURCE_FETCH_REQUESTED = "source.fetch.requested"
    SOURCE_FETCH_COMPLETED = "source.fetch.completed"
    SOURCE_FETCH_FAILED = "source.fetch.failed"
    RAW_ITEM_CREATED = "raw.item.created"
    ARTICLE_NORMALIZED = "article.normalized"
    ARTICLE_ENRICHED = "article.enriched"
    ARTICLE_DUPLICATE_DETECTED = "article.duplicate_detected"
    ARTICLE_DEDUPLICATED = "article.deduplicated"
    CLUSTER_CREATED = "cluster.created"
    CLUSTER_UPDATED = "cluster.updated"
    SCORE_UPDATED = "score.updated"
    TREND_UPDATED = "trend.updated"
    ALERT_CREATED = "alert.created"
    ALERT_DELIVERY_REQUESTED = "alert.delivery.requested"
    ALERT_DELIVERED = "alert.delivered"
    NEWS_LIST_UPDATED = "ui.news.updated"
    PIPELINE_ERROR = "pipeline.error"

    @classmethod
    def is_broadcast(cls, topic: str) -> bool:
        """Return True if the topic should be broadcast to all subscribers."""
        return topic in (
            cls.ALERT_CREATED,
            cls.ALERT_DELIVERED,
            cls.NEWS_LIST_UPDATED,
        )
