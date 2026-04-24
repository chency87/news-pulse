from datetime import UTC, datetime
from typing import Any, cast

from sqlalchemy.orm import Session

from news_pulse.clustering.service import ClusteringService
from news_pulse.db.models import Article, Cluster, RawItem, Source
from news_pulse.enrichment.service import EnrichmentService
from news_pulse.prefilter import NewsPrefilterService


class FakeLLMService:
    def __init__(self) -> None:
        self.summarize_calls = 0
        self.extract_entities_calls = 0

    def is_available(self) -> bool:
        return True

    async def summarize(self, content: str) -> str:
        self.summarize_calls += 1
        return f"LLM summary: {content[:20]}"

    async def extract_entities(self, content: str) -> dict[str, str]:
        self.extract_entities_calls += 1
        return {}


def _prefilter_metadata(article: Article) -> dict[str, Any]:
    return cast(dict[str, Any], article.metadata_json["prefilter"])


def _article(
    db_session: Session,
    title: str,
    content: str,
    url: str,
    source: Source | None = None,
) -> Article:
    source = source or Source(
        name="Example Feed",
        platform="rss",
        source_type="news-org",
        confidence=80,
        feed_url="https://example.test/feed.xml",
    )
    raw_item = RawItem(
        source=source,
        external_id=url,
        url=url,
        content_hash=f"hash-{url}",
        fetched_at=datetime.now(UTC),
        payload_storage_uri=f"memory://{url}",
        payload_content_type="application/xml",
        trace_id="trace-1",
    )
    article = Article(
        raw_item=raw_item,
        source=source,
        title=title,
        content=content,
        url=url,
        canonical_url=url,
        fetched_at=raw_item.fetched_at,
        region="all",
        verification_status="unverified",
    )
    db_session.add(article)
    db_session.commit()
    return article


def test_prefilter_assigns_field_metadata(db_session: Session) -> None:
    article = _article(
        db_session,
        title="Cyber attack disrupts government systems",
        content="Security teams are investigating a cyber attack.",
        url="https://example.test/cyber-attack",
    )

    result = NewsPrefilterService(db_session).prefilter_article(article.id)

    assert result.field == "conflict_security"
    assert result.should_summarize is True
    prefilter = _prefilter_metadata(article)
    assert prefilter["field"] == "conflict_security"
    assert prefilter["fingerprint"]


def test_prefilter_marks_duplicate_by_fingerprint(db_session: Session) -> None:
    source = Source(
        name="Example Feed",
        platform="rss",
        source_type="news-org",
        confidence=80,
        feed_url="https://example.test/feed.xml",
    )
    first = _article(
        db_session,
        title="Market rally follows inflation report",
        content="Markets rallied after the latest inflation report.",
        url="https://example.test/market-1",
        source=source,
    )
    service = NewsPrefilterService(db_session)
    service.prefilter_article(first.id)
    db_session.commit()
    second = _article(
        db_session,
        title="Market rally follows inflation report",
        content="Markets rallied after the latest inflation report.",
        url="https://mirror.example.test/market-1",
        source=source,
    )

    result = service.prefilter_article(second.id)

    assert result.duplicate_of_article_id == first.id
    assert result.should_summarize is False
    assert second.duplicate_of_article_id == first.id
    assert _prefilter_metadata(second)["reason"] == "duplicate"
    assert _prefilter_metadata(second)["match_strategy"] == "fingerprint"


def test_prefilter_marks_near_duplicate_rewrite(db_session: Session) -> None:
    source = Source(
        name="Example Feed",
        platform="rss",
        source_type="news-org",
        confidence=80,
        feed_url="https://example.test/feed.xml",
    )
    first = _article(
        db_session,
        title="Virus outbreak prompts health warning from officials",
        content="Hospitals prepare as officials report a virus outbreak in the city.",
        url="https://example.test/health-rewrite-1",
        source=source,
    )
    service = NewsPrefilterService(db_session)
    service.prefilter_article(first.id)
    db_session.commit()
    second = _article(
        db_session,
        title="Health officials report city virus outbreak as hospitals prepare",
        content="Officials said hospitals are preparing after the city virus outbreak.",
        url="https://mirror.example.test/health-rewrite-1",
        source=source,
    )

    result = service.prefilter_article(second.id)
    prefilter = _prefilter_metadata(second)

    assert result.duplicate_of_article_id == first.id
    assert result.match_strategy == "similarity"
    assert prefilter["match_strategy"] == "similarity"
    assert prefilter["similarity_score"] >= service.similarity_threshold


def test_prefilter_does_not_merge_different_same_field_story(db_session: Session) -> None:
    source = Source(
        name="Example Feed",
        platform="rss",
        source_type="news-org",
        confidence=80,
        feed_url="https://example.test/feed.xml",
    )
    first = _article(
        db_session,
        title="Virus outbreak prompts health warning from officials",
        content="Hospitals prepare as officials report a virus outbreak in the city.",
        url="https://example.test/health-different-1",
        source=source,
    )
    service = NewsPrefilterService(db_session)
    service.prefilter_article(first.id)
    db_session.commit()
    second = _article(
        db_session,
        title="Vaccine trial shows promise for heart disease patients",
        content="Researchers published hospital trial results for a new vaccine.",
        url="https://example.test/health-different-2",
        source=source,
    )

    result = service.prefilter_article(second.id)

    assert result.duplicate_of_article_id is None
    assert result.should_summarize is True


def test_duplicate_article_skips_llm_summary_and_copies_representative(
    db_session: Session,
) -> None:
    source = Source(
        name="Example Feed",
        platform="rss",
        source_type="news-org",
        confidence=80,
        feed_url="https://example.test/feed.xml",
    )
    first = _article(
        db_session,
        title="Health officials warn of virus outbreak",
        content="Health officials warn of a virus outbreak.",
        url="https://example.test/health-1",
        source=source,
    )
    first.summary = "Representative health summary"
    NewsPrefilterService(db_session).prefilter_article(first.id)
    db_session.commit()
    second = _article(
        db_session,
        title="Health officials warn of virus outbreak",
        content="Health officials warn of a virus outbreak.",
        url="https://mirror.example.test/health-1",
        source=source,
    )

    fake_llm = FakeLLMService()
    service = EnrichmentService(db_session, use_llm=True)
    cast(Any, service)._llm_service = fake_llm

    service.enrich_article(second.id)

    assert second.duplicate_of_article_id == first.id
    assert second.summary == "Representative health summary"
    assert fake_llm.summarize_calls == 0
    assert fake_llm.extract_entities_calls == 0


def test_general_representative_article_skips_llm_and_uses_original_summary(
    db_session: Session,
) -> None:
    article = _article(
        db_session,
        title="Community festival opens downtown",
        content=(
            "Community organizers opened a downtown festival with music, food, "
            "and family activities for local residents."
        ),
        url="https://example.test/community-festival",
    )

    fake_llm = FakeLLMService()
    service = EnrichmentService(db_session, use_llm=True)
    cast(Any, service)._llm_service = fake_llm

    service.enrich_article(article.id)

    assert fake_llm.summarize_calls == 0
    assert fake_llm.extract_entities_calls == 0
    assert article.summary == (
        "Community organizers opened a downtown festival with music, food, and family activities "
        "for local residents."
    )
    decision = article.metadata_json["enrichment_decision"]
    assert decision["action"] == "show_original"
    assert decision["reason"] == "low_value_field"


def test_duplicate_article_joins_representative_cluster(db_session: Session) -> None:
    first = _article(
        db_session,
        title="Military attack reported near border",
        content="A military attack was reported near the border.",
        url="https://example.test/conflict-1",
    )
    cluster = Cluster(
        title=first.title,
        summary=first.content,
        first_seen_at=first.fetched_at,
        latest_seen_at=first.fetched_at,
        region="all",
    )
    db_session.add(cluster)
    db_session.flush()
    first.cluster_id = cluster.id
    second = _article(
        db_session,
        title="Military attack reported near border",
        content="A military attack was reported near the border.",
        url="https://mirror.example.test/conflict-1",
        source=first.source,
    )
    second.duplicate_of_article_id = first.id
    db_session.commit()

    cluster_id = ClusteringService(db_session).cluster_article(second.id)

    assert cluster_id == cluster.id
    assert second.cluster_id == cluster.id
