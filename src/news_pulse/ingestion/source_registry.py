"""Source Registry CRUD service."""

from __future__ import annotations

from datetime import UTC
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from news_pulse.connectors.base import ConnectorRegistry
from news_pulse.db.base import new_id, utcnow
from news_pulse.db.models import (
    FetchTier,
    Region,
    Source,
    SourceHealth,
    SourceType,
)


class SourceRegistryError(Exception):
    """Base exception for source registry errors."""


class SourceNotFoundError(SourceRegistryError):
    """Source not found."""


class InvalidSourceConfigError(SourceRegistryError):
    """Invalid source configuration."""


class SourceRegistry:
    """CRUD operations for sources."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def create(
        self,
        name: str,
        platform: str,
        source_type: str,
        url: str | None = None,
        feed_url: str | None = None,
        handle: str | None = None,
        region: str = Region.ALL.value,
        confidence: int = 50,
        fetch_tier: str = FetchTier.T2.value,
        baseline_posts_per_day: float | None = None,
        tags: list[str] | None = None,
        config: dict[str, Any] | None = None,
        enabled: bool = True,
    ) -> Source:
        """Create a new source."""
        self._validate_platform(platform)
        self._validate_source_type(source_type)
        self._validate_fetch_tier(fetch_tier)
        self._validate_region(region)

        source = Source(
            id=new_id(),
            name=name,
            platform=platform,
            source_type=source_type,
            url=url,
            feed_url=feed_url,
            handle=handle,
            region=region,
            confidence=confidence,
            fetch_tier=fetch_tier,
            baseline_posts_per_day=baseline_posts_per_day,
            tags=tags or [],
            config=config or {},
            enabled=enabled,
        )
        self.session.add(source)
        self.session.commit()
        return source

    def get(self, source_id: str) -> Source | None:
        """Get a source by ID."""
        return self.session.get(Source, source_id)

    def get_or_raise(self, source_id: str) -> Source:
        """Get a source by ID or raise."""
        source = self.session.get(Source, source_id)
        if not source:
            raise SourceNotFoundError(f"Source not found: {source_id}")
        return source

    def list(
        self,
        platform: str | None = None,
        source_type: str | None = None,
        fetch_tier: str | None = None,
        region: str | None = None,
        enabled: bool | None = None,
    ) -> list[Source]:
        """List sources with optional filters."""
        stmt = select(Source)
        if platform:
            stmt = stmt.where(Source.platform == platform)
        if source_type:
            stmt = stmt.where(Source.source_type == source_type)
        if fetch_tier:
            stmt = stmt.where(Source.fetch_tier == fetch_tier)
        if region:
            stmt = stmt.where(Source.region == region)
        if enabled is not None:
            stmt = stmt.where(Source.enabled == enabled)
        return list(self.session.execute(stmt).scalars().all())

    def list_enabled(self) -> list[Source]:
        """List all enabled sources."""
        return self.list(enabled=True)

    def list_by_tier(self, tier: str) -> list[Source]:
        """List sources by fetch tier."""
        return self.list(fetch_tier=tier, enabled=True)

    def update(
        self,
        source_id: str,
        name: str | None = None,
        url: str | None = None,
        feed_url: str | None = None,
        handle: str | None = None,
        region: str | None = None,
        confidence: int | None = None,
        fetch_tier: str | None = None,
        baseline_posts_per_day: float | None = None,
        tags: list[str] | None = None,
        config: dict[str, Any] | None = None,
        enabled: bool | None = None,
    ) -> Source:
        """Update a source."""
        source = self.get_or_raise(source_id)

        if name is not None:
            source.name = name
        if url is not None:
            source.url = url
        if feed_url is not None:
            source.feed_url = feed_url
        if handle is not None:
            source.handle = handle
        if region is not None:
            self._validate_region(region)
            source.region = region
        if confidence is not None:
            source.confidence = max(0, min(100, confidence))
        if fetch_tier is not None:
            self._validate_fetch_tier(fetch_tier)
            source.fetch_tier = fetch_tier
        if baseline_posts_per_day is not None:
            source.baseline_posts_per_day = max(0, baseline_posts_per_day)
        if tags is not None:
            source.tags = tags
        if config is not None:
            source.config = config
        if enabled is not None:
            source.enabled = enabled

        self.session.commit()
        return source

    def delete(self, source_id: str, hard: bool = False) -> None:
        """Delete a source."""
        source = self.get_or_raise(source_id)
        if hard:
            self.session.delete(source)
        else:
            source.enabled = False
        self.session.commit()

    def get_health(self, source_id: str) -> SourceHealth | None:
        """Get source health."""
        source = self.get_or_raise(source_id)
        return source.health

    def update_health(
        self,
        source_id: str,
        last_success_at: Any | None = None,
        last_failure_at: Any | None = None,
        last_error_class: str | None = None,
        last_error_message: str | None = None,
        last_latency_ms: int | None = None,
        last_item_count: int | None = None,
        cursor: dict[str, Any] | None = None,
    ) -> SourceHealth:
        """Update source health."""
        health = self.session.execute(
            select(SourceHealth).where(SourceHealth.source_id == source_id)
        ).scalar_one_or_none()

        if health is None:
            health = SourceHealth(id=new_id(), source_id=source_id)
            self.session.add(health)

        if last_success_at is not None:
            health.last_success_at = last_success_at
        if last_failure_at is not None:
            health.last_failure_at = last_failure_at
        if last_error_class is not None:
            health.last_error_class = last_error_class
        if last_error_message is not None:
            health.last_error_message = last_error_message
        if last_latency_ms is not None:
            health.last_latency_ms = last_latency_ms
        if last_item_count is not None:
            health.last_item_count = last_item_count
        if cursor is not None:
            health.cursor = cursor

        self.session.commit()
        return health

    def enable(self, source_id: str) -> Source:
        """Enable a source."""
        return self.update(source_id, enabled=True)

    def disable(self, source_id: str) -> Source:
        """Disable a source."""
        return self.update(source_id, enabled=False)

    def is_healthy(self, source_id: str, max_age_hours: int = 24) -> bool:
        """Check if source is healthy (fetched recently)."""
        health = self.get_health(source_id)
        if not health:
            return False

        if health.last_failure_at:
            return False

        if not health.last_success_at:
            return False

        from datetime import timedelta

        success_at = health.last_success_at
        if success_at.tzinfo is None:
            success_at = success_at.replace(tzinfo=UTC)

        age = utcnow() - success_at
        return age < timedelta(hours=max_age_hours)

    def _validate_platform(self, platform: str) -> None:
        """Validate platform."""
        if platform not in ConnectorRegistry.list_platforms():
            raise InvalidSourceConfigError(
                f"Invalid platform: {platform}. "
                f"Valid options: {ConnectorRegistry.list_platforms()}"
            )

    def _validate_source_type(self, source_type: str) -> None:
        """Validate source type."""
        valid = [t.value for t in SourceType]
        if source_type not in valid:
            raise InvalidSourceConfigError(
                f"Invalid source_type: {source_type}. Valid options: {valid}"
            )

    def _validate_fetch_tier(self, tier: str) -> None:
        """Validate fetch tier."""
        valid = [t.value for t in FetchTier]
        if tier not in valid:
            raise InvalidSourceConfigError(
                f"Invalid fetch_tier: {tier}. Valid options: {valid}"
            )

    def _validate_region(self, region: str) -> None:
        """Validate region."""
        valid = [r.value for r in Region]
        if region not in valid:
            raise InvalidSourceConfigError(
                f"Invalid region: {region}. Valid options: {valid}"
            )