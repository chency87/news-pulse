import asyncio
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from news_pulse.alerts.service import AlertRuleEngine
from news_pulse.broker.messages import (
    ArticleEnrichedPayload,
    ArticleNormalizedPayload,
    RawItemCreatedPayload,
)
from news_pulse.connectors.base import ConnectorRawItem, FetchResult
from news_pulse.db.models import (
    Alert,
    AlertRule,
    Article,
    Cluster,
    EnrichmentDecisionRecord,
    NotificationDelivery,
    OSINTScore,
    RawItem,
    Source,
    TrendSnapshot,
)
from news_pulse.ingestion.payload_store import FileSystemRawPayloadStore
from news_pulse.ingestion.service import IngestionService
from news_pulse.notifications.service import ChannelRegistry, NotificationDispatcher
from news_pulse.pipeline import workers


class StaticIntegrationConnector:
    platform = "rss"

    async def fetch(self, source: Source, cursor: dict[str, object] | None = None) -> FetchResult:
        payload = {
            "title": "Missile attack prompts security alert in Israel",
            "summary": (
                "A missile attack created a major security alert near Israel. "
                "Military officials reported emergency response activity and "
                "regional security monitoring. "
                * 8
            ),
            "link": "https://example.test/security/story-1",
            "author": "Integration Desk",
        }
        return FetchResult(
            items=[
                ConnectorRawItem(
                    external_id="story-1",
                    url="https://example.test/security/story-1",
                    payload=str(payload).encode("utf-8"),
                    payload_content_type="application/python-feedparser-entry",
                    fetched_at=datetime.now(UTC),
                )
            ],
            cursor={"etag": "next"},
        )


class FakeWebhookChannel:
    sent: list[tuple[str, str]] = []

    async def send(self, alert: Alert, destination: str) -> tuple[bool, str]:
        self.sent.append((alert.id, destination))
        return True, ""


def test_end_to_end_source_to_delivered_alert(
    db_session: Session,
    tmp_path,
    monkeypatch,
) -> None:
    """Exercise the local happy path without external network delivery."""

    @contextmanager
    def session_factory() -> Iterator[Session]:
        yield db_session

    monkeypatch.setattr(workers, "get_session", session_factory)
    monkeypatch.setitem(ChannelRegistry._channels, "webhook", FakeWebhookChannel)
    FakeWebhookChannel.sent = []

    source = Source(
        name="Integration Security Feed",
        platform="rss",
        source_type="news-org",
        confidence=95,
        baseline_posts_per_day=0.1,
        feed_url="https://example.test/feed.xml",
        enabled=True,
    )
    rule = AlertRule(
        id="integration-security",
        name="Integration Security Rule",
        enabled=True,
        suppression_window_minutes=30,
        conditions={"topics": ["conflict", "security"], "min_osint_quality": 0.1},
        delivery_channels=[
            {
                "type": "webhook",
                "destination": "https://example.test/webhook",
            }
        ],
    )
    db_session.add_all([source, rule])
    db_session.commit()

    ingestion = IngestionService(
        session=db_session,
        connectors={"rss": StaticIntegrationConnector()},
        payload_store=FileSystemRawPayloadStore(str(tmp_path)),
    )
    raw_items = asyncio.run(ingestion.fetch_source(source.id, trace_id="integration"))
    assert len(raw_items) == 1

    normalized = workers.handle_raw_item_created(
        RawItemCreatedPayload(raw_item_id=raw_items[0].id, source_id=source.id)
    )
    assert isinstance(normalized, ArticleNormalizedPayload)

    enriched = workers.handle_article_normalized(normalized)
    assert isinstance(enriched, ArticleEnrichedPayload)

    cluster_payload = workers.handle_article_enriched(enriched)
    score_payloads = workers.handle_cluster_updated(cluster_payload)
    trend_payloads = workers.handle_score_updated(score_payloads[0])

    engine = AlertRuleEngine(db_session)
    alert_ids = engine.suppress_duplicate_alerts(
        engine.evaluate_cluster(cluster_payload.cluster_id)
    )
    delivery_ids = asyncio.run(NotificationDispatcher(db_session).deliver_alert(alert_ids[0]))

    article = db_session.get(Article, normalized.article_id)
    assert article is not None
    assert article.summary
    assert {"conflict", "security"}.issubset(set(article.metadata_json["topics"]))
    decision = db_session.execute(select(EnrichmentDecisionRecord)).scalar_one()
    assert decision.article_id == article.id
    assert db_session.get(RawItem, raw_items[0].id) is not None
    assert db_session.get(Cluster, cluster_payload.cluster_id) is not None
    assert db_session.execute(select(OSINTScore)).scalars().all()
    assert trend_payloads
    assert db_session.execute(select(TrendSnapshot)).scalars().all()
    assert len(alert_ids) == 1
    delivery = db_session.get(NotificationDelivery, delivery_ids[0])
    assert delivery is not None
    assert delivery.status == "delivered"
    assert FakeWebhookChannel.sent == [(alert_ids[0], "https://example.test/webhook")]
