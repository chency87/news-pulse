from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from news_pulse.db.models import Article, OSINTScore, RawItem, Source
from news_pulse.scoring.service import OSINTScoringService


def test_score_article_loads_source_relationship_and_persists_score(db_session: Session) -> None:
    source = Source(
        name="Official Feed",
        platform="rss",
        source_type="official",
        confidence=80,
        feed_url="https://example.test/feed.xml",
    )
    raw_item = RawItem(
        source=source,
        external_id="item-1",
        url="https://example.test/item-1",
        content_hash="hash-1",
        fetched_at=datetime.now(UTC),
        payload_storage_uri="memory://item-1",
        payload_content_type="application/xml",
        trace_id="trace-1",
    )
    article = Article(
        raw_item=raw_item,
        source=source,
        title="Official update",
        content="A long enough official update with a named author.",
        url="https://example.test/item-1",
        canonical_url="https://example.test/item-1",
        published_at=None,
        fetched_at=raw_item.fetched_at,
        authors=["Reporter"],
        verification_status="unverified",
    )
    db_session.add(article)
    db_session.commit()

    breakdown = OSINTScoringService(db_session).score_article(article.id)

    score = db_session.execute(select(OSINTScore)).scalar_one()
    assert breakdown.score_id == score.id
    assert score.target_type == "article"
    assert score.target_id == article.id
    assert score.source_reliability == 1.0
    assert "Bonus for official source" in score.reasons


def test_score_article_accepts_naive_published_at(db_session: Session) -> None:
    source = Source(
        name="Naive Time Feed",
        platform="rss",
        source_type="news-org",
        confidence=80,
        feed_url="https://example.test/feed.xml",
    )
    raw_item = RawItem(
        source=source,
        external_id="item-1",
        url="https://example.test/item-1",
        content_hash="hash-1",
        fetched_at=datetime.now(UTC),
        payload_storage_uri="memory://item-1",
        payload_content_type="application/xml",
        trace_id="trace-1",
    )
    article = Article(
        raw_item=raw_item,
        source=source,
        title="Naive time update",
        content="A local SQLite row can return naive datetimes.",
        url="https://example.test/item-1",
        canonical_url="https://example.test/item-1",
        published_at=datetime.now().replace(tzinfo=None),
        fetched_at=raw_item.fetched_at,
        verification_status="unverified",
    )
    db_session.add(article)
    db_session.commit()

    breakdown = OSINTScoringService(db_session).score_article(article.id)

    assert breakdown.score_id
