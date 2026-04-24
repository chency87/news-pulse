"""Tests for API endpoints."""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from news_pulse.db.base import Base
from news_pulse.db.models import (
    Article,
    EnrichmentDecisionRecord,
    PushDecisionRecord,
    RawItem,
    Source,
    SourceFetchAttempt,
    TrendSnapshot,
)


@pytest.fixture
def api_engine() -> Engine:
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    return engine


@pytest.fixture
def api_session(api_engine: Engine) -> Iterator[Session]:
    SessionFactory = sessionmaker(bind=api_engine)
    session = SessionFactory()
    yield session
    session.close()


@pytest.fixture
def api_client(api_session: Session) -> Iterator[TestClient]:
    """Create test client for API."""
    from news_pulse.api.main import app
    from news_pulse.db.session import get_session as db_get_session

    def override_get_session() -> Iterator[Session]:
        yield api_session

    app.dependency_overrides[db_get_session] = override_get_session
    with TestClient(app) as client:
        yield client
    app.dependency_overrides.clear()


def test_dashboard_page_is_served(api_client: TestClient) -> None:
    response = api_client.get("/dashboard")

    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
    assert "News Pulse | Command Desk" in response.text
    assert "Field Discovery" in response.text
    assert 'id="m-sources"' in response.text
    assert "Sources" in response.text
    assert "Scanning the wires" in response.text


def test_api_root_remains_json(api_client: TestClient) -> None:
    response = api_client.get("/")

    assert response.status_code == 200
    assert response.json() == {"name": "News Pulse API", "version": "0.1.0"}


def test_deep_health_endpoint_returns_component_report(
    api_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from news_pulse.runtime.health import ComponentHealth, DeepHealthReport

    def fake_deep_health() -> DeepHealthReport:
        return DeepHealthReport(
            status="healthy",
            components={"database": ComponentHealth(status="healthy", detail="ok")},
        )

    monkeypatch.setattr("news_pulse.api.routes.system.run_deep_health", fake_deep_health)

    response = api_client.get("/health/deep")

    assert response.status_code == 200
    assert response.json()["status"] == "healthy"
    assert response.json()["components"]["database"]["detail"] == "ok"


def test_article_response_includes_decision_metadata(
    api_client: TestClient,
    api_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    article = _article_with_decision(api_session)

    @contextmanager
    def session_factory() -> Iterator[Session]:
        yield api_session

    monkeypatch.setattr("news_pulse.api.routes.articles.get_session", session_factory)

    response = api_client.get(f"/articles/{article.id}")

    assert response.status_code == 200
    payload = response.json()
    assert payload["enrichment_decision"]["action"] == "show_original"
    assert payload["enrichment_status"]["summary_source"] == "fallback"
    assert payload["enrichment_status"]["llm_summary_used"] is False
    assert payload["prefilter"]["reason"] == "representative"


def test_article_response_cleans_repeated_content(
    api_client: TestClient,
    api_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    article = _article_with_decision(api_session)
    article.content = (
        "Security officials reported a major alert near the border. "
        "Security officials reported a major alert near the border. "
        "Emergency response teams remain on standby."
    )
    api_session.commit()

    @contextmanager
    def session_factory() -> Iterator[Session]:
        yield api_session

    monkeypatch.setattr("news_pulse.api.routes.articles.get_session", session_factory)

    response = api_client.get(f"/articles/{article.id}")

    assert response.status_code == 200
    assert response.json()["content"] == (
        "Security officials reported a major alert near the border. "
        "Emergency response teams remain on standby."
    )


def test_decision_routes_return_ledgers(
    api_client: TestClient,
    api_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    article = _article_with_decision(api_session)
    enrichment = EnrichmentDecisionRecord(
        article_id=article.id,
        action="show_original",
        allow_summary_llm=False,
        allow_entity_llm=False,
        should_fetch_full_content=False,
        summary_source="original",
        reason="content_too_short",
        field="general",
        metadata_json={},
    )
    push = PushDecisionRecord(
        candidate_type="article",
        candidate_id=article.id,
        action="monitor_only",
        priority="normal",
        reason="Matched monitor",
        package_template="monitor_record",
        dedupe_key="candidate",
        channels=[],
        metadata_json={"source": "test"},
    )
    api_session.add_all([enrichment, push])
    api_session.commit()

    @contextmanager
    def session_factory() -> Iterator[Session]:
        yield api_session

    monkeypatch.setattr("news_pulse.api.routes.decisions.get_session", session_factory)

    enrichment_response = api_client.get(f"/decisions/enrichment?article_id={article.id}")
    push_response = api_client.get(
        f"/decisions/push?candidate_type=article&candidate_id={article.id}"
    )

    assert enrichment_response.status_code == 200
    assert enrichment_response.json()[0]["reason"] == "content_too_short"
    assert push_response.status_code == 200
    assert push_response.json()[0]["action"] == "monitor_only"


def test_source_fetch_attempt_route_returns_history(
    api_client: TestClient,
    api_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = Source(
        name="API Source",
        platform="rss",
        source_type="news-org",
        feed_url="https://example.test/feed.xml",
    )
    api_session.add(source)
    api_session.flush()
    api_session.add(
        SourceFetchAttempt(
            source_id=source.id,
            trace_id="trace-1",
            status="succeeded",
            started_at=datetime.now(UTC),
            finished_at=datetime.now(UTC),
            latency_ms=10,
            item_count=2,
            new_item_count=1,
            cursor={},
        )
    )
    api_session.commit()

    @contextmanager
    def session_factory() -> Iterator[Session]:
        yield api_session

    monkeypatch.setattr("news_pulse.api.routes.sources.get_session", session_factory)

    response = api_client.get(f"/sources/{source.id}/fetch-attempts")

    assert response.status_code == 200
    assert response.json()[0]["status"] == "succeeded"
    assert response.json()[0]["new_item_count"] == 1


def test_metrics_and_trends_endpoint_include_trend_data(
    api_client: TestClient,
    api_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    api_session.add(
        TrendSnapshot(
            scope="topic",
            key="security",
            window_minutes=360,
            count=7,
            baseline=2.0,
            multiplier=3.5,
            level="high",
        )
    )
    api_session.commit()

    @contextmanager
    def session_factory() -> Iterator[Session]:
        yield api_session

    import news_pulse.api.routes.system as system_routes

    monkeypatch.setattr(system_routes, "get_session", session_factory)

    metrics_response = api_client.get("/metrics")
    trends_response = api_client.get("/trends?limit=5")

    assert metrics_response.status_code == 200
    assert metrics_response.json()["trends"] == 1
    assert trends_response.status_code == 200
    assert trends_response.json()[0]["key"] == "security"
    assert trends_response.json()[0]["multiplier"] == 3.5


def test_stream_topics_only_include_broadcast_topics() -> None:
    from news_pulse.api.routes.stream import _broadcast_topics

    assert _broadcast_topics("alert.created,article.enriched,cluster.updated") == [
        "alert.created"
    ]


def _article_with_decision(session: Session) -> Article:
    source = Source(
        name="API Source",
        platform="rss",
        source_type="news-org",
        feed_url="https://example.test/feed.xml",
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
    article = Article(
        raw_item=raw_item,
        source=source,
        title="API story",
        content="API story content",
        fetched_at=raw_item.fetched_at,
        verification_status="unverified",
        metadata_json={
            "prefilter": {"reason": "representative", "field": "general"},
            "enrichment_decision": {
                "action": "show_original",
                "summary_source": "original",
                "allow_summary_llm": False,
                "reason": "content_too_short",
            },
            "enrichment_status": {
                "summary_source": "fallback",
                "llm_summary_used": False,
                "llm_summary_allowed": False,
            },
        },
    )
    session.add(article)
    session.commit()
    return article
