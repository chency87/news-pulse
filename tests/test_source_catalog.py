"""Tests for packaged source catalog adaptation."""

from sqlalchemy.orm import Session

from news_pulse.cli import _sync_default_sources
from news_pulse.db.models import Source
from news_pulse.ingestion.source_catalog import (
    adapt_catalog_entry,
    load_source_catalog,
    sync_source_catalog,
)


def test_load_packaged_news_alert_catalog_contains_all_sources() -> None:
    sources = load_source_catalog()

    assert len(sources) == 668
    assert {source["platform"] for source in sources} >= {
        "bluesky",
        "rss",
        "telegram",
        "reddit",
        "mastodon",
        "youtube",
    }


def test_adapt_bluesky_catalog_entry_uses_public_author_feed_config() -> None:
    spec = adapt_catalog_entry(
        {
            "id": "noelreports",
            "name": "NOELREPORTS",
            "handle": "@noelreports.com",
            "platform": "bluesky",
            "source_type": "osint",
            "fetch_tier": "T1",
            "confidence": 95,
            "region": "europe-russia",
            "feed_url": "https://bsky.app/profile/noelreports.com",
            "url": "https://bsky.app/profile/noelreports.com",
            "tags": [],
        }
    )

    assert spec["id"] == "noelreports"
    assert spec["handle"] == "noelreports.com"
    assert spec["config"]["pds_url"] == "https://public.api.bsky.app"
    assert spec["config"]["feed_type"] == "author"
    assert spec["config"]["news_alert_source_id"] == "noelreports"


def test_adapt_mastodon_catalog_entry_extracts_instance_config() -> None:
    spec = adapt_catalog_entry(
        {
            "id": "mastodon-briankrebs",
            "name": "Brian Krebs",
            "handle": "@briankrebs@infosec.exchange",
            "platform": "mastodon",
            "source_type": "reporter",
            "fetch_tier": "T1",
            "confidence": 90,
            "region": "all",
            "feed_url": "https://infosec.exchange/@briankrebs",
            "url": "https://infosec.exchange/@briankrebs",
            "tags": [],
        }
    )

    assert spec["handle"] == "briankrebs"
    assert spec["config"]["instance_url"] == "https://infosec.exchange"


def test_sync_source_catalog_is_idempotent(db_session: Session) -> None:
    first = sync_source_catalog(db_session)
    second = sync_source_catalog(db_session)

    assert first.total == 668
    assert first.added == 668
    assert second.total == 668
    assert second.added == 0
    assert second.updated == 0
    assert second.skipped == 668
    source = db_session.get(Source, "noelreports")
    assert source is not None
    assert source.enabled is False


def test_sync_source_catalog_can_import_enabled(db_session: Session) -> None:
    result = sync_source_catalog(db_session, enabled=True)

    assert result.added == 668
    source = db_session.get(Source, "noelreports")
    assert source is not None
    assert source.enabled is True


def test_default_source_sync_reenables_starter_sources_after_disabled_catalog(
    db_session: Session,
) -> None:
    sync_source_catalog(db_session)

    added, updated = _sync_default_sources(db_session)

    assert added == 1
    assert updated == 2
    enabled_names = {
        source.name for source in db_session.query(Source).filter(Source.enabled).all()
    }
    assert enabled_names == {"Al Jazeera", "BBC World", "Hacker News"}
