"""Cluster routes."""

from fastapi import APIRouter

from news_pulse.api.schemas import ClusterResponse
from news_pulse.db.models import Cluster
from news_pulse.db.session import get_session

router = APIRouter(prefix="/clusters", tags=["clusters"])


@router.get("", response_model=list[ClusterResponse])
def list_clusters(region: str | None = None, limit: int = 50):
    with get_session() as session:
        from sqlalchemy import select

        stmt = select(Cluster)
        if region:
            stmt = stmt.where(Cluster.region == region)

        clusters = session.execute(stmt).scalars().all()[:limit]
        return [
            ClusterResponse(
                id=c.id,
                title=c.title,
                summary=c.summary,
                region=c.region,
                topics=c.topics,
                source_count=c.source_count,
                source_diversity=c.source_diversity,
                severity=c.severity,
                confidence=c.confidence,
            )
            for c in clusters
        ]