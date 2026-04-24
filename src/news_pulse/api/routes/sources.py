"""Source management routes."""

from fastapi import APIRouter, HTTPException

from news_pulse.api.schemas import (
    SourceCreateRequest,
    SourceFetchAttemptResponse,
    SourceResponse,
)
from news_pulse.db.models import SourceFetchAttempt
from news_pulse.db.session import get_session
from news_pulse.ingestion.source_registry import SourceRegistry

router = APIRouter(prefix="/sources", tags=["sources"])


@router.get("", response_model=list[SourceResponse])
def list_sources(
    platform: str | None = None,
    enabled: bool | None = None,
    limit: int = 100,
):
    with get_session() as session:
        registry = SourceRegistry(session)
        sources = registry.list(platform=platform, enabled=enabled)
        return [
            SourceResponse(
                id=s.id,
                name=s.name,
                platform=s.platform,
                source_type=s.source_type,
                fetch_tier=s.fetch_tier,
                region=s.region,
                confidence=s.confidence,
                enabled=s.enabled,
                baseline_posts_per_day=s.baseline_posts_per_day,
            )
            for s in sources[:limit]
        ]


@router.post("", response_model=SourceResponse)
def create_source(request: SourceCreateRequest):
    with get_session() as session:
        registry = SourceRegistry(session)
        source = registry.create(
            name=request.name,
            platform=request.platform,
            source_type=request.source_type,
            url=request.url,
            feed_url=request.feed_url,
            handle=request.handle,
            region=request.region,
            confidence=request.confidence,
            fetch_tier=request.fetch_tier,
        )
        return SourceResponse(
            id=source.id,
            name=source.name,
            platform=source.platform,
            source_type=source.source_type,
            fetch_tier=source.fetch_tier,
            region=source.region,
            confidence=source.confidence,
            enabled=source.enabled,
            baseline_posts_per_day=source.baseline_posts_per_day,
        )


@router.get("/{source_id}", response_model=SourceResponse)
def get_source(source_id: str):
    with get_session() as session:
        registry = SourceRegistry(session)
        source = registry.get(source_id)
        if not source:
            raise HTTPException(status_code=404, detail="Source not found")
        return SourceResponse(
            id=source.id,
            name=source.name,
            platform=source.platform,
            source_type=source.source_type,
            fetch_tier=source.fetch_tier,
            region=source.region,
            confidence=source.confidence,
            enabled=source.enabled,
            baseline_posts_per_day=source.baseline_posts_per_day,
        )


@router.get("/{source_id}/fetch-attempts", response_model=list[SourceFetchAttemptResponse])
def list_source_fetch_attempts(source_id: str, limit: int = 50):
    with get_session() as session:
        from sqlalchemy import select

        registry = SourceRegistry(session)
        if not registry.get(source_id):
            raise HTTPException(status_code=404, detail="Source not found")

        attempts = session.execute(
            select(SourceFetchAttempt)
            .where(SourceFetchAttempt.source_id == source_id)
            .order_by(SourceFetchAttempt.started_at.desc())
            .limit(limit)
        ).scalars().all()
        return [
            SourceFetchAttemptResponse(
                id=attempt.id,
                source_id=attempt.source_id,
                trace_id=attempt.trace_id,
                status=attempt.status,
                started_at=attempt.started_at,
                finished_at=attempt.finished_at,
                latency_ms=attempt.latency_ms,
                item_count=attempt.item_count,
                new_item_count=attempt.new_item_count,
                error_class=attempt.error_class,
                error_message=attempt.error_message,
            )
            for attempt in attempts
        ]


@router.delete("/{source_id}")
def delete_source(source_id: str, hard: bool = False):
    with get_session() as session:
        registry = SourceRegistry(session)
        registry.delete(source_id, hard=hard)
        return {"deleted": source_id}
