from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime

from typer.testing import CliRunner

from news_pulse.cli import app
from news_pulse.connectors.base import BaseConnector, ConnectorRawItem, FetchResult
from news_pulse.db.models import Alert, Article, NotificationDelivery, RawItem, Source
from news_pulse.runtime.supervisor import (
    publish_pending_alert_created,
    publish_pending_article_normalized,
    run_ingest_once,
)


class StaticConnector(BaseConnector):
    platform = "rss"

    async def fetch(self, source: Source, cursor: dict[str, object] | None = None) -> FetchResult:
        return FetchResult(
            items=[
                ConnectorRawItem(
                    external_id="item-1",
                    url="https://example.test/story",
                    title="Story",
                    payload=b"{'title': 'Story', 'link': 'https://example.test/story'}",
                    payload_content_type="application/python-feedparser-entry",
                    fetched_at=datetime.now(UTC),
                )
            ]
        )


class RecordingPublisher:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, str], str | None]] = []

    def publish(
        self,
        topic: str,
        payload: dict[str, str],
        trace_id: str | None = None,
    ) -> None:
        self.events.append((topic, payload, trace_id))


def test_run_ingest_once_publishes_raw_item_events(db_session) -> None:
    source = Source(
        name="Runtime Feed",
        platform="rss",
        source_type="news-org",
        feed_url="https://example.test/feed.xml",
        enabled=True,
    )
    db_session.add(source)
    db_session.commit()

    @contextmanager
    def session_factory() -> Iterator:
        yield db_session

    publisher = RecordingPublisher()

    import asyncio

    result = asyncio.run(
        run_ingest_once(
            publisher,
            session_factory=session_factory,
            trace_id_prefix="test",
        )
    )

    assert result.sources_seen == 1
    assert result.raw_items_created == 0
    assert result.events_published == 1
    assert result.failures == 0
    assert publisher.events == [
        (
            "source.fetch.requested",
            {"source_id": source.id},
            publisher.events[0][2],
        )
    ]
    assert publisher.events[0][2].startswith(f"test:rss:{source.id}:")


def test_publish_pending_article_normalized_republishes_unenriched_articles(
    db_session,
) -> None:
    source = Source(
        name="Runtime Feed",
        platform="rss",
        source_type="news-org",
        feed_url="https://example.test/feed.xml",
        enabled=True,
    )
    raw_item = RawItem(
        source=source,
        external_id="item-1",
        url="https://example.test/story",
        content_hash="hash-1",
        fetched_at=datetime.now(UTC),
        payload_storage_uri="memory://item-1",
        payload_content_type="application/xml",
        trace_id="trace-1",
    )
    pending = Article(
        raw_item=raw_item,
        source=source,
        title="Pending Story",
        content="Pending story content.",
        url=raw_item.url,
        canonical_url=raw_item.url,
        fetched_at=raw_item.fetched_at,
        verification_status="unverified",
    )
    enriched = Article(
        raw_item=RawItem(
            source=source,
            external_id="item-2",
            url="https://example.test/story-2",
            content_hash="hash-2",
            fetched_at=datetime.now(UTC),
            payload_storage_uri="memory://item-2",
            payload_content_type="application/xml",
            trace_id="trace-2",
        ),
        source=source,
        title="Enriched Story",
        content="Enriched story content.",
        url="https://example.test/story-2",
        canonical_url="https://example.test/story-2",
        fetched_at=datetime.now(UTC),
        verification_status="unverified",
        metadata_json={"prefilter": {"reason": "representative"}},
    )
    db_session.add_all([pending, enriched])
    db_session.commit()

    @contextmanager
    def session_factory() -> Iterator:
        yield db_session

    publisher = RecordingPublisher()

    result = publish_pending_article_normalized(
        publisher,
        session_factory=session_factory,
        trace_id_prefix="test-recovery",
    )

    assert result.articles_seen == 2
    assert result.events_published == 1
    assert publisher.events == [
        (
            "article.normalized",
            {
                "article_id": pending.id,
                "raw_item_id": pending.raw_item_id,
                "source_id": pending.source_id,
            },
            publisher.events[0][2],
        )
    ]
    assert publisher.events[0][2].startswith("test-recovery:article:")


def test_publish_pending_alert_created_republishes_undelivered_alerts(
    db_session,
) -> None:
    pending = Alert(
        title="Pending Alert",
        summary="Pending alert summary.",
        severity="high",
        confidence=0.8,
        matched_rule_ids=["rule-1"],
    )
    delivered = Alert(
        title="Delivered Alert",
        summary="Delivered alert summary.",
        severity="high",
        confidence=0.8,
        matched_rule_ids=["rule-1"],
    )
    db_session.add_all([pending, delivered])
    db_session.flush()
    db_session.add(
        NotificationDelivery(
            alert_id=delivered.id,
            channel="webhook",
            destination="https://example.test/webhook",
            status="delivered",
        )
    )
    db_session.commit()

    @contextmanager
    def session_factory() -> Iterator:
        yield db_session

    publisher = RecordingPublisher()

    result = publish_pending_alert_created(
        publisher,
        session_factory=session_factory,
        trace_id_prefix="test-recovery",
    )

    assert result.alerts_seen == 2
    assert result.events_published == 1
    assert publisher.events == [
        (
            "alert.delivery.requested",
            {"alert_id": pending.id},
            publisher.events[0][2],
        )
    ]
    assert publisher.events[0][2].startswith("test-recovery:alert:")


def test_current_runtime_commands_are_registered() -> None:
    result = CliRunner().invoke(app, ["--help"])

    assert result.exit_code == 0
    assert "start" in result.output
    assert "run-fetch-worker" in result.output
    assert "run-enrichment-worker" in result.output
    assert "run-delivery-worker" in result.output
    assert "run-ingest" in result.output
    assert "run-api" in result.output
    assert "runtime-smoke" in result.output
    assert "rules-validate" in result.output
    assert "rules-explain" in result.output


def test_bootstrap_runtime_reports_total_sources(
    db_session,
    monkeypatch,
) -> None:
    from news_pulse.runtime import bootstrap as runtime_bootstrap

    enabled = Source(
        name="Enabled",
        platform="rss",
        source_type="news-org",
        feed_url="https://example.test/enabled.xml",
        enabled=True,
    )
    disabled = Source(
        name="Disabled",
        platform="rss",
        source_type="news-org",
        feed_url="https://example.test/disabled.xml",
        enabled=False,
    )
    db_session.add_all([enabled, disabled])
    db_session.commit()

    @contextmanager
    def session_factory() -> Iterator:
        yield db_session

    monkeypatch.setattr(runtime_bootstrap, "get_session", session_factory)

    result = runtime_bootstrap.bootstrap_runtime(sync_rules=False, migrate=False)

    assert result.enabled_sources == 1
    assert result.total_sources == 2


def test_init_database_clears_redis_pipeline_state(monkeypatch) -> None:
    calls: list[str] = []

    monkeypatch.setattr("news_pulse.db.session.init_db", lambda: calls.append("init_db"))
    monkeypatch.setattr(
        "news_pulse.broker.redis_state.clear_pipeline_state",
        lambda: calls.append("clear_pipeline_state") or 3,
    )

    result = CliRunner().invoke(app, ["init-database"])

    assert result.exit_code == 0
    assert calls == ["init_db", "clear_pipeline_state"]
    assert "Cleared 3 queued Redis pipeline keys." in result.output
