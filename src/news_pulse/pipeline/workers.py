"""Worker function boundaries for the event pipeline.

Each handler processes one stage and returns the payload for the next stage.
This enables event-driven, decoupled processing.
"""

import logging
from sqlalchemy import select

from news_pulse.broker.messages import (
    ArticleEnrichedPayload,
    ArticleNormalizedPayload,
    ClusterUpdatedPayload,
    IngestionEventPayload,
    RawItemCreatedPayload,
    ScoreUpdatedPayload,
    TrendUpdatedPayload,
)
from news_pulse.clustering.service import ClusteringService
from news_pulse.connectors.base import FetchError
from news_pulse.db.models import TrendSnapshot
from news_pulse.db.session import get_session
from news_pulse.enrichment.service import EnrichmentService
from news_pulse.ingestion.payload_store import FileSystemRawPayloadStore
from news_pulse.ingestion.service import IngestionService
from news_pulse.normalization.service import NormalizationService
from news_pulse.scoring.service import OSINTScoringService
from news_pulse.trends.service import TrendDetectionService

logger = logging.getLogger(__name__)


async def handle_source_fetch_requested(
    source_id: str,
    trace_id: str,
    event_publisher: object | None = None,
) -> list[str]:
    """Fetch a source and return created raw item IDs."""
    service = IngestionService.create(get_session, event_publisher=event_publisher)
    try:
        raw_items = await service.fetch_source(source_id=source_id, trace_id=trace_id)
        return [item.id for item in raw_items]
    except FetchError as e:
        logger.info(f"Fetch failed for source {source_id}: {e}")
        return []
    except Exception as e:
        logger.error(f"Unexpected error fetching source {source_id}: {e}", exc_info=True)
        return []


def handle_raw_item_created(payload: IngestionEventPayload) -> ArticleNormalizedPayload:
    """Normalize a raw item and return the normalized article event payload."""

    service = NormalizationService.create(get_session)
    article_id = service.normalize_raw_item(payload.raw_item_id)
    if not article_id:
        raise ValueError(f"Raw item could not be normalized: {payload.raw_item_id}")
    return ArticleNormalizedPayload(
        article_id=article_id,
        raw_item_id=payload.raw_item_id,
        source_id=payload.source_id,
        priority=payload.priority
    )


def handle_article_normalized(payload: ArticleNormalizedPayload) -> ArticleEnrichedPayload:
    """Enrich an article and return the enriched event payload."""

    service = EnrichmentService.create(get_session)
    service.enrich_article(payload.article_id)
    return ArticleEnrichedPayload(article_id=payload.article_id, priority=payload.priority)


def handle_article_enriched(payload: ArticleEnrichedPayload) -> ClusterUpdatedPayload:
    """Deduplicate/cluster an enriched article and return cluster update payload."""

    service = ClusteringService.create(get_session)
    cluster_id = service.cluster_article(payload.article_id)
    return ClusterUpdatedPayload(cluster_id=cluster_id, article_ids=[payload.article_id])


def handle_cluster_updated(payload: ClusterUpdatedPayload) -> list[ScoreUpdatedPayload]:
    """Score a cluster and articles, then return score update payloads."""

    service = OSINTScoringService.create(get_session)
    cluster_score = service.score_cluster(payload.cluster_id)
    score_payloads = [
        ScoreUpdatedPayload(
            target_type="cluster",
            target_id=payload.cluster_id,
            score_id=cluster_score.score_id,
        )
    ]
    for article_id in payload.article_ids:
        article_score = service.score_article(article_id)
        score_payloads.append(
            ScoreUpdatedPayload(
                target_type="article",
                target_id=article_id,
                score_id=article_score.score_id,
            )
        )
    return score_payloads


def handle_score_updated(payload: ScoreUpdatedPayload) -> list[TrendUpdatedPayload]:
    """Update trends after scoring and return trend update payloads."""

    service = TrendDetectionService.create(get_session)
    snapshot_ids = [
        *service.calculate_region_activity(),
        *service.calculate_source_activity(),
        *service.calculate_topic_velocity(),
    ]
    
    # Surgical fetch for trend details
    with get_session() as session:
        snapshots = session.execute(
            select(TrendSnapshot).where(TrendSnapshot.id.in_(snapshot_ids))
        ).scalars().all()
        
        return [
            TrendUpdatedPayload(
                trend_snapshot_id=snapshot.id,
                scope=snapshot.scope,
                key=snapshot.key,
            )
            for snapshot in snapshots
        ]
