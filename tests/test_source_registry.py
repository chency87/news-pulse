"""Tests for SourceRegistry."""

from datetime import UTC, datetime

import pytest
from sqlalchemy.orm import Session

from news_pulse.db.models import FetchTier, Region, Source
from news_pulse.ingestion.source_registry import (
    InvalidSourceConfigError,
    SourceNotFoundError,
    SourceRegistry,
)


@pytest.fixture
def registry(db_session: Session) -> SourceRegistry:
    return SourceRegistry(db_session)


def _source() -> Source:
    now = datetime.now(UTC)
    return Source(
        name="Test Source",
        platform="rss",
        source_type="news-org",
        feed_url="https://example.test/feed.xml",
        region=Region.ALL.value,
        confidence=50,
        fetch_tier=FetchTier.T2.value,
        created_at=now,
        updated_at=now,
    )


def test_create_source(registry: SourceRegistry, db_session: Session) -> None:
    source = registry.create(
        name="Test Source",
        platform="rss",
        source_type="news-org",
        feed_url="https://example.test/feed.xml",
        region="all",
        confidence=75,
        fetch_tier="T1",
    )

    assert source.id is not None
    assert source.name == "Test Source"
    assert source.platform == "rss"
    assert source.source_type == "news-org"
    assert source.confidence == 75
    assert source.fetch_tier == "T1"
    assert source.enabled is True


def test_create_source_invalid_platform(registry: SourceRegistry) -> None:
    with pytest.raises(InvalidSourceConfigError) as exc_info:
        registry.create(
            name="Bad Platform",
            platform="invalid_platform",
            source_type="news-org",
        )
    assert "Invalid platform" in str(exc_info.value)


def test_create_source_invalid_source_type(registry: SourceRegistry) -> None:
    with pytest.raises(InvalidSourceConfigError) as exc_info:
        registry.create(
            name="Bad Type",
            platform="rss",
            source_type="invalid_type",
        )
    assert "Invalid source_type" in str(exc_info.value)


def test_create_source_invalid_fetch_tier(registry: SourceRegistry) -> None:
    with pytest.raises(InvalidSourceConfigError) as exc_info:
        registry.create(
            name="Bad Tier",
            platform="rss",
            source_type="news-org",
            fetch_tier="T99",
        )
    assert "Invalid fetch_tier" in str(exc_info.value)


def test_get_source(registry: SourceRegistry, db_session: Session) -> None:
    source = _source()
    db_session.add(source)
    db_session.commit()

    found = registry.get(source.id)
    assert found is not None
    assert found.id == source.id


def test_get_source_not_found(registry: SourceRegistry) -> None:
    result = registry.get("non-existent-id")
    assert result is None


def test_get_or_raise(registry: SourceRegistry, db_session: Session) -> None:
    source = _source()
    db_session.add(source)
    db_session.commit()

    found = registry.get_or_raise(source.id)
    assert found.id == source.id


def test_get_or_raise_raises(registry: SourceRegistry) -> None:
    with pytest.raises(SourceNotFoundError):
        registry.get_or_raise("non-existent-id")


def test_list_sources(registry: SourceRegistry, db_session: Session) -> None:
    for i in range(3):
        source = _source()
        source.name = f"Source {i}"
        source.platform = "rss" if i % 2 == 0 else "web"
        db_session.add(source)
    db_session.commit()

    all_sources = registry.list()
    assert len(all_sources) >= 3

    rss_sources = registry.list(platform="rss")
    assert len(rss_sources) >= 2

    web_sources = registry.list(platform="web")
    assert len(web_sources) >= 1


def test_list_enabled(registry: SourceRegistry, db_session: Session) -> None:
    source = _source()
    source.enabled = True
    db_session.add(source)

    disabled = _source()
    disabled.name = "Disabled"
    disabled.enabled = False
    db_session.add(disabled)
    db_session.commit()

    enabled = registry.list_enabled()
    assert any(s.id == source.id for s in enabled)
    assert not any(s.id == disabled.id for s in enabled)


def test_update_source(registry: SourceRegistry, db_session: Session) -> None:
    source = _source()
    db_session.add(source)
    db_session.commit()

    updated = registry.update(
        source.id,
        name="Updated Name",
        confidence=90,
    )

    assert updated.name == "Updated Name"
    assert updated.confidence == 90


def test_update_confidence_clamped(registry: SourceRegistry, db_session: Session) -> None:
    source = _source()
    db_session.add(source)
    db_session.commit()

    updated = registry.update(source.id, confidence=150)
    assert updated.confidence == 100

    updated = registry.update(source.id, confidence=-10)
    assert updated.confidence == 0


def test_delete_soft(registry: SourceRegistry, db_session: Session) -> None:
    source = _source()
    db_session.add(source)
    db_session.commit()

    registry.delete(source.id, hard=False)

    deleted = db_session.get(Source, source.id)
    assert deleted is not None
    assert deleted.enabled is False


def test_delete_hard(registry: SourceRegistry, db_session: Session) -> None:
    source = _source()
    db_session.add(source)
    db_session.commit()
    source_id = source.id

    registry.delete(source_id, hard=True)

    deleted = db_session.get(Source, source_id)
    assert deleted is None


def test_enable_source(registry: SourceRegistry, db_session: Session) -> None:
    source = _source()
    source.enabled = False
    db_session.add(source)
    db_session.commit()

    enabled = registry.enable(source.id)
    assert enabled.enabled is True


def test_disable_source(registry: SourceRegistry, db_session: Session) -> None:
    source = _source()
    source.enabled = True
    db_session.add(source)
    db_session.commit()

    disabled = registry.disable(source.id)
    assert disabled.enabled is False


def test_get_health(registry: SourceRegistry, db_session: Session) -> None:
    source = _source()
    db_session.add(source)
    db_session.commit()

    health = registry.update_health(source.id)

    assert health is not None
    assert health.source_id == source.id


def test_update_health(registry: SourceRegistry, db_session: Session) -> None:
    source = _source()
    db_session.add(source)
    db_session.commit()

    now = datetime.now(UTC)

    health = registry.update_health(
        source.id,
        last_success_at=now,
        last_failure_at=None,
        last_latency_ms=150,
        last_item_count=5,
    )

    assert health.last_success_at is not None
    assert health.last_latency_ms == 150
    assert health.last_item_count == 5


def test_is_healthy_true(registry: SourceRegistry, db_session: Session) -> None:
    source = _source()
    db_session.add(source)
    db_session.commit()

    now = datetime.now(UTC)

    registry.update_health(source.id, last_success_at=now)

    assert registry.is_healthy(source.id) is True


def test_is_healthy_false_no_health(registry: SourceRegistry, db_session: Session) -> None:
    source = _source()
    db_session.add(source)
    db_session.commit()

    assert registry.is_healthy(source.id) is False


def test_is_healthy_false_has_failure(registry: SourceRegistry, db_session: Session) -> None:
    source = _source()
    db_session.add(source)
    db_session.commit()

    now = datetime.now(UTC)

    registry.update_health(source.id, last_failure_at=now)

    assert registry.is_healthy(source.id) is False


def test_list_by_tier(registry: SourceRegistry, db_session: Session) -> None:
    t1_source = _source()
    t1_source.fetch_tier = "T1"
    db_session.add(t1_source)

    t2_source = _source()
    t2_source.name = "T2 Source"
    t2_source.fetch_tier = "T2"
    db_session.add(t2_source)

    t1_disabled = _source()
    t1_disabled.name = "T1 Disabled"
    t1_disabled.fetch_tier = "T1"
    t1_disabled.enabled = False
    db_session.add(t1_disabled)
    db_session.commit()

    t1_sources = registry.list_by_tier("T1")
    assert any(s.id == t1_source.id for s in t1_sources)
    assert not any(s.id == t1_disabled.id for s in t1_sources)
    assert not any(s.id == t2_source.id for s in t1_sources)