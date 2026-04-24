import asyncio
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

import zmq

from news_pulse.broker.events import Event, PipelineEventWorker, Topics, _bind_socket
from news_pulse.broker.messages import (
    ArticleEnrichedPayload,
    ArticleNormalizedPayload,
    ClusterUpdatedPayload,
    ScoreUpdatedPayload,
    TrendUpdatedPayload,
)
from news_pulse.db.models import Article, RawItem, Source, TrendSnapshot
from news_pulse.pipeline import workers


def test_bind_socket_reports_address_conflict() -> None:
    class BusySocket:
        def bind(self, address: str) -> None:
            raise zmq.ZMQError(zmq.EADDRINUSE)

    with pytest.raises(RuntimeError, match="address already in use"):
        _bind_socket(BusySocket(), "tcp://127.0.0.1:5555", "event ingest")


def test_handle_score_updated_returns_created_trend_payloads(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = Source(
        name="Trend Feed",
        platform="rss",
        source_type="news-org",
        confidence=75,
        baseline_posts_per_day=0.1,
        fetch_tier="T1",
        feed_url="https://trend.example.test/feed.xml",
    )
    now = datetime.now(UTC)
    articles = []
    for index in range(6):
        raw_item = RawItem(
            source=source,
            external_id=f"item-{index}",
            url=f"https://trend.example.test/{index}",
            content_hash=f"hash-{index}",
            fetched_at=now,
            payload_storage_uri=f"memory://item-{index}",
            payload_content_type="application/xml",
            trace_id="trace-1",
        )
        articles.append(
            Article(
                raw_item=raw_item,
                source=source,
                title=f"Trend story {index}",
                content="security update",
                url=raw_item.url,
                canonical_url=raw_item.url,
                fetched_at=now,
                region="us",
                metadata_json={"topics": ["security"]},
                verification_status="unverified",
            )
        )
    db_session.add_all(articles)
    db_session.commit()

    @contextmanager
    def fake_get_session() -> Iterator[Session]:
        yield db_session

    monkeypatch.setattr(workers, "get_session", fake_get_session)

    payloads = workers.handle_score_updated(
        ScoreUpdatedPayload(target_type="article", target_id=articles[0].id, score_id="score-1")
    )

    snapshots = db_session.execute(select(TrendSnapshot)).scalars().all()
    payload_scopes = {(payload.scope, payload.key) for payload in payloads}
    assert {(snapshot.scope, snapshot.key) for snapshot in snapshots} == payload_scopes
    assert ("region", "us") in payload_scopes
    assert ("topic", "security") in payload_scopes


def test_pipeline_event_worker_publishes_complete_score_payload(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    worker = PipelineEventWorker()
    published: list[tuple[str, dict[str, object], str | None]] = []

    def fake_handle_cluster_updated(payload: ClusterUpdatedPayload) -> list[ScoreUpdatedPayload]:
        assert payload.cluster_id == "cluster-1"
        return [
            ScoreUpdatedPayload(
                target_type="cluster",
                target_id="cluster-1",
                score_id="score-1",
            )
        ]

    async def fake_publish(
        topic: str, payload: dict[str, object], trace_id: str | None = None, **kwargs: object
    ) -> None:
        published.append((topic, payload, trace_id, kwargs.get("priority")))

    monkeypatch.setattr(workers, "handle_cluster_updated", fake_handle_cluster_updated)
    monkeypatch.setattr(worker, "_publish", fake_publish)
    monkeypatch.setattr(
        "news_pulse.broker.events._evaluate_cluster_alerts",
        lambda cluster_id: [],
    )

    event = Event(
        topic="cluster.updated",
        payload={"cluster_id": "cluster-1", "article_ids": ["article-1"]},
        trace_id="trace-1",
    )
    asyncio.run(worker.handle_cluster_updated(event))

    assert published == [
        (
            "score.updated",
            {
                "target_type": "cluster",
                "target_id": "cluster-1",
                "score_id": "score-1",
            },
            "trace-1",
            "T2",
        )
    ]


def test_pipeline_event_worker_handles_score_updated(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    worker = PipelineEventWorker()
    published: list[tuple[str, dict[str, object], str | None]] = []

    def fake_handle_score_updated(payload: ScoreUpdatedPayload) -> list[TrendUpdatedPayload]:
        assert payload.score_id == "score-1"
        return [
            TrendUpdatedPayload(
                trend_snapshot_id="trend-1",
                scope="region",
                key="us",
            )
        ]

    async def fake_publish(
        topic: str, payload: dict[str, object], trace_id: str | None = None, **kwargs: object
    ) -> None:
        published.append((topic, payload, trace_id, kwargs.get("priority")))

    monkeypatch.setattr(workers, "handle_score_updated", fake_handle_score_updated)
    monkeypatch.setattr(worker, "_publish", fake_publish)

    event = Event(
        topic="score.updated",
        payload={"target_type": "cluster", "target_id": "cluster-1", "score_id": "score-1"},
        trace_id="trace-1",
    )
    asyncio.run(worker.handle_score_updated(event))

    assert published == [
        (
            "trend.updated",
            {
                "trend_snapshot_id": "trend-1",
                "scope": "region",
                "key": "us",
            },
            "trace-1",
            "T2",
        )
    ]


def test_pipeline_event_worker_does_not_block_loop_for_sync_stage(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    worker = PipelineEventWorker()
    published: list[tuple[str, dict[str, object], str | None]] = []

    def fake_handle_article_normalized(
        payload: ArticleNormalizedPayload,
    ) -> ArticleEnrichedPayload:
        assert payload.article_id == "article-1"
        time.sleep(0.1)
        return ArticleEnrichedPayload(article_id=payload.article_id, priority=payload.priority)

    async def fake_publish(
        topic: str, payload: dict[str, object], trace_id: str | None = None, **kwargs: object
    ) -> None:
        published.append((topic, payload, trace_id, kwargs.get("priority")))

    monkeypatch.setattr(workers, "handle_article_normalized", fake_handle_article_normalized)
    monkeypatch.setattr(worker, "_publish", fake_publish)

    async def _run() -> None:
        event = Event(
            topic="article.normalized",
            payload={
                "article_id": "article-1",
                "raw_item_id": "raw-1",
                "source_id": "source-1",
                "priority": "T3",
            },
            trace_id="trace-1",
        )
        # handle_article_normalized is now fast (buffers and returns)
        await worker.handle_article_normalized(event)

    asyncio.run(_run())

    # Dashboard update is immediate (T1)
    assert published == [
        ("ui.news.updated", {
            "article_id": "article-1",
            "raw_item_id": "raw-1",
            "source_id": "source-1",
            "priority": "T3",
        }, "trace-1", "T1"),
    ]
    
    # Check that it's in the buffer
    assert worker._enrich_buffer.pop_all() == ["article-1|T3"]


def test_pipeline_event_worker_subscribes_to_alert_delivery_requests() -> None:
    worker = PipelineEventWorker()

    assert Topics.ALERT_DELIVERY_REQUESTED in worker.topics


def test_pipeline_event_worker_handles_alert_delivery_requested(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    delivered: list[str] = []
    published: list[tuple[str, dict[str, object], str | None, str | None]] = []

    class FakeDispatcher:
        def __init__(self, session: object) -> None:
            self.session = session

        async def deliver_alert(self, alert_id: str) -> list[str]:
            delivered.append(alert_id)
            return ["delivery-1"]

    class FakeSessionContext:
        def __enter__(self) -> object:
            return object()

        def __exit__(self, *args: object) -> None:
            return None

    monkeypatch.setattr(
        "news_pulse.notifications.service.NotificationDispatcher",
        FakeDispatcher,
    )
    monkeypatch.setattr(
        "news_pulse.db.session.get_session",
        lambda: FakeSessionContext(),
    )

    worker = PipelineEventWorker()
    
    async def fake_publish(
        topic: str, payload: dict[str, object], trace_id: str | None = None, **kwargs: object
    ) -> None:
        published.append((topic, payload, trace_id, kwargs.get("priority")))

    monkeypatch.setattr(worker, "_publish", fake_publish)
    event = Event(
        topic="alert.delivery.requested",
        payload={"alert_id": "alert-1"},
        trace_id="trace-1",
    )

    asyncio.run(worker.handle_alert_delivery_requested(event))

    assert delivered == ["alert-1"]
    assert published == [
        (
            "alert.delivered",
            {"alert_id": "alert-1", "delivery_ids": ["delivery-1"]},
            "trace-1",
            "T1",
        )
    ]
