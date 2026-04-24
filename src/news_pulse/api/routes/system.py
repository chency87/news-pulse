"""System routes (health, metrics)."""

from fastapi import APIRouter

from news_pulse.api.schemas import DeepHealthResponse, HealthResponse, MetricsResponse
from news_pulse.config import get_settings
from news_pulse.db.session import get_session
from news_pulse.runtime.health import run_deep_health

router = APIRouter(tags=["system"])


@router.get("/health", response_model=HealthResponse)
def health():
    settings = get_settings()
    return HealthResponse(
        status="healthy",
        environment=settings.environment,
        storage_mode=settings.storage_mode,
    )


@router.get("/health/deep", response_model=DeepHealthResponse)
def deep_health():
    """Run deeper component checks for operators."""

    return run_deep_health().to_dict()


@router.get("/metrics", response_model=MetricsResponse)
def get_metrics():
    with get_session() as session:
        from sqlalchemy import func, select

        from news_pulse.db.models import Alert, Article, Cluster, Source, TrendSnapshot

        sources_count = session.execute(
            select(func.count(Source.id))
        ).scalar() or 0

        articles_count = session.execute(
            select(func.count(Article.id))
        ).scalar() or 0

        clusters_count = session.execute(
            select(func.count(Cluster.id))
        ).scalar() or 0

        alerts_count = session.execute(
            select(func.count(Alert.id))
        ).scalar() or 0

        trends_count = session.execute(
            select(func.count(TrendSnapshot.id))
        ).scalar() or 0

        # Calculate region counts
        region_stmt = select(Article.region, func.count(Article.id)).group_by(Article.region)
        region_counts_raw = session.execute(region_stmt).all()
        region_counts = {r: c for r, c in region_counts_raw if r}

        return MetricsResponse(
            sources=sources_count,
            articles=articles_count,
            clusters=clusters_count,
            trends=trends_count,
            alerts=alerts_count,
            article_counts_by_region=region_counts,
        )


@router.get("/trends")
def list_trends(scope: str | None = None, limit: int = 50):
    with get_session() as session:
        from sqlalchemy import select

        from news_pulse.db.models import TrendSnapshot

        stmt = select(TrendSnapshot).order_by(TrendSnapshot.created_at.desc())
        if scope:
            stmt = stmt.where(TrendSnapshot.scope == scope)

        trends = session.execute(stmt.limit(limit)).scalars().all()
        return [
            {
                "id": t.id,
                "scope": t.scope,
                "key": t.key,
                "count": t.count,
                "baseline": t.baseline,
                "multiplier": t.multiplier,
                "level": t.level,
            }
            for t in trends
        ]
