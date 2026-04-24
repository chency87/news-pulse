from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from news_pulse.broker.messages import ArticleEnrichedPayload
from news_pulse.clustering.service import ClusteringService
from news_pulse.db.models import Article, Cluster, ClusterArticle, RawItem, Source
from news_pulse.pipeline import workers


def _source(name: str = "Source") -> Source:
    return Source(
        name=name,
        platform="rss",
        source_type="news-org",
        confidence=70,
        feed_url=f"https://{name.lower()}.example.test/feed.xml",
    )


def _article(
    source: Source,
    *,
    title: str,
    canonical_url: str | None,
    fetched_at: datetime,
    topics: list[str] | None = None,
    severity: str | None = None,
) -> Article:
    metadata: dict[str, object] = {}
    if topics is not None:
        metadata["topics"] = topics
    if severity is not None:
        metadata["estimated_severity"] = severity

    raw_item = RawItem(
        source=source,
        external_id=f"{title}-raw",
        url=canonical_url,
        content_hash=f"{title}-hash",
        fetched_at=fetched_at,
        payload_storage_uri=f"memory://{title}",
        payload_content_type="application/xml",
        trace_id="trace-1",
    )
    return Article(
        raw_item=raw_item,
        source=source,
        title=title,
        content=f"{title} content",
        summary=f"{title} summary",
        url=canonical_url,
        canonical_url=canonical_url,
        fetched_at=fetched_at,
        region="us",
        metadata_json=metadata,
        verification_status="unverified",
    )


def test_cluster_article_creates_cluster_and_link(db_session: Session) -> None:
    source = _source()
    article = _article(
        source,
        title="First story",
        canonical_url="https://example.test/story",
        fetched_at=datetime.now(UTC),
        topics=["politics"],
        severity="medium",
    )
    db_session.add(article)
    db_session.commit()

    cluster_id = ClusteringService(db_session).cluster_article(article.id)

    cluster = db_session.get(Cluster, cluster_id)
    link = db_session.execute(select(ClusterArticle)).scalar_one()
    assert cluster is not None
    assert article.cluster_id == cluster_id
    assert link.cluster_id == cluster_id
    assert link.article_id == article.id
    assert cluster.topics == ["politics"]
    assert cluster.severity == "medium"
    assert cluster.source_count == 1
    assert cluster.source_diversity == 1


def test_cluster_article_joins_existing_cluster_by_canonical_url(db_session: Session) -> None:
    now = datetime.now(UTC)
    source_a = _source("SourceA")
    source_b = _source("SourceB")
    first = _article(
        source_a,
        title="Initial report",
        canonical_url="https://example.test/shared",
        fetched_at=now,
        topics=["security"],
    )
    second = _article(
        source_b,
        title="Follow up report",
        canonical_url="https://example.test/shared",
        fetched_at=now + timedelta(minutes=5),
        topics=["security", "conflict"],
        severity="high",
    )
    db_session.add_all([first, second])
    db_session.commit()

    service = ClusteringService(db_session)
    cluster_id = service.cluster_article(first.id)
    second_cluster_id = service.cluster_article(second.id)

    second = db_session.get(Article, second.id)
    cluster = db_session.get(Cluster, cluster_id)
    assert second_cluster_id == cluster_id
    assert second.cluster_id == cluster_id
    assert cluster is not None
    assert cluster.topics == ["conflict", "security"]
    assert cluster.severity == "high"
    assert cluster.source_count == 2
    assert cluster.source_diversity == 2
    assert len(db_session.execute(select(ClusterArticle)).scalars().all()) == 2


def test_cluster_article_does_not_merge_missing_canonical_urls(db_session: Session) -> None:
    now = datetime.now(UTC)
    source = _source()
    first = _article(source, title="No url one", canonical_url=None, fetched_at=now)
    second = _article(
        source,
        title="No url two",
        canonical_url=None,
        fetched_at=now + timedelta(minutes=1),
    )
    db_session.add_all([first, second])
    db_session.commit()

    service = ClusteringService(db_session)
    first_cluster_id = service.cluster_article(first.id)
    second_cluster_id = service.cluster_article(second.id)

    assert first_cluster_id != second_cluster_id
    assert len(db_session.execute(select(Cluster)).scalars().all()) == 2


def test_handle_article_enriched_returns_cluster_payload(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _source()
    article = _article(
        source,
        title="Pipeline story",
        canonical_url="https://example.test/pipeline",
        fetched_at=datetime.now(UTC),
    )
    db_session.add(article)
    db_session.commit()

    @contextmanager
    def fake_get_session() -> Iterator[Session]:
        yield db_session

    monkeypatch.setattr(workers, "get_session", fake_get_session)

    payload = workers.handle_article_enriched(ArticleEnrichedPayload(article_id=article.id))

    assert payload.article_ids == [article.id]
    assert payload.cluster_id == article.cluster_id
