import asyncio
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import create_engine, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.orm import sessionmaker

from news_pulse.db.base import Base
from news_pulse.db.models import Article, ArticleEntity, Entity, RawItem, Source
from news_pulse.enrichment.service import EnrichmentService
from news_pulse.config import get_settings


class AsyncLLM:
    def is_available(self) -> bool:
        return True

    async def summarize(self, content: str) -> str:
        return f"summary: {content[:12]}"

    async def extract_entities(self, content: str) -> dict[str, list[str]]:
        return {"people": ["Jane Doe"], "orgs": ["Acme Corp"]}


class RecordingLLM:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def is_available(self) -> bool:
        return True

    async def summarize(self, content: str) -> str:
        self.calls.append("summarize")
        return f"summary: {content[:12]}"

    async def extract_entities(self, content: str) -> dict[str, list[str]]:
        self.calls.append("extract_entities")
        return {}


class BatchRecordingLLM:
    def __init__(self) -> None:
        self.batch_inputs: list[list[dict[str, str]]] = []

    def is_available(self) -> bool:
        return True

    async def summarize_batch(self, items: list[dict[str, str]]) -> dict[str, str]:
        self.batch_inputs.append(items)
        return {item["id"]: f"summary: {item['title']}" for item in items}

    async def summarize(self, content: str) -> str:
        raise AssertionError("single summarize should not be called for batch enrichment")

    async def extract_entities(self, content: str) -> dict[str, list[str]]:
        raise AssertionError("LLM entity extraction should not be called")


class RecordingSummaryInputLLM:
    def __init__(self) -> None:
        self.summary_inputs: list[str] = []

    def is_available(self) -> bool:
        return True

    async def summarize(self, content: str) -> str:
        self.summary_inputs.append(content)
        return "trimmed summary"

    async def extract_entities(self, content: str) -> dict[str, list[str]]:
        return {}


class FailingSummaryLLM:
    def __init__(self) -> None:
        self.summarize_calls = 0
        self.extract_entities_calls = 0

    def is_available(self) -> bool:
        return True

    async def summarize(self, content: str) -> str:
        self.summarize_calls += 1
        raise TimeoutError("summary timed out")

    async def extract_entities(self, content: str) -> dict[str, list[str]]:
        self.extract_entities_calls += 1
        return {}


class FailingBatchLLM:
    def is_available(self) -> bool:
        return True

    async def summarize_batch(self, items: list[dict[str, str]]) -> dict[str, str]:
        raise TimeoutError("batch timed out")

    async def summarize(self, content: str) -> str:
        raise AssertionError("single summarize should not be called after batch failure")

    async def extract_entities(self, content: str) -> dict[str, list[str]]:
        raise AssertionError("LLM entity extraction should not be called")


def test_create_summary_runs_llm_inside_existing_event_loop(db_session: Session) -> None:
    article = Article(
        id="article-1",
        raw_item_id="raw-1",
        source_id="source-1",
        title="Title",
        content="Article content for summary.",
        fetched_at=datetime.now(UTC),
        verification_status="unverified",
    )
    # Ensure service uses the SAME session as the test
    @contextmanager
    def test_session_factory():
        yield db_session
    service = EnrichmentService(test_session_factory)
    service._llm_service = AsyncLLM()

    async def _run() -> None:
        service._create_summary(article)

    asyncio.run(_run())

    assert article.summary == "summary: Article cont"


def test_extract_entities_uses_deterministic_matching_only(db_session: Session) -> None:
    source = Source(
        id="source-1",
        name="Source",
        platform="rss",
        source_type="news-org",
        feed_url="https://example.test/feed.xml",
    )
    raw_item = RawItem(
        id="raw-1",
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
        id="article-1",
        raw_item=raw_item,
        source=source,
        title="Jane Doe briefs Acme Corp",
        content="Jane Doe briefs Acme Corp.",
        fetched_at=raw_item.fetched_at,
        verification_status="unverified",
    )
    db_session.add(article)
    db_session.commit()

    # Ensure service uses the SAME session as the test
    @contextmanager
    def test_session_factory():
        yield db_session
    service = EnrichmentService(test_session_factory)
    service._llm_service = AsyncLLM()

    async def _run() -> None:
        service._extract_entities(article)

    asyncio.run(_run())
    db_session.commit()

    entities = db_session.execute(select(Entity)).scalars().all()
    links = db_session.execute(select(ArticleEntity)).scalars().all()

    assert entities == []
    assert links == []


def test_enrich_article_uses_llm_summary_without_llm_entity_extraction(
    db_session: Session,
) -> None:
    source = Source(
        id="source-1",
        name="Source",
        platform="rss",
        source_type="news-org",
        feed_url="https://example.test/feed.xml",
    )
    raw_item = RawItem(
        id="raw-1",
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
        id="article-1",
        raw_item=raw_item,
        source=source,
        title="Unique government technology briefing",
        content="A unique government technology briefing described a new cyber policy.",
        fetched_at=raw_item.fetched_at,
        verification_status="unverified",
    )
    db_session.add(article)
    db_session.commit()

    llm = RecordingLLM()
    # Ensure service uses the SAME session as the test for visibility
    @contextmanager
    def test_session_factory():
        yield db_session
    
    service = EnrichmentService(test_session_factory)
    service._llm_service = llm

    service.enrich_article(article.id)
    article = db_session.get(Article, article.id)

    assert llm.calls == ["summarize"]
    assert article.summary == "summary: A unique gov"
    assert article.metadata_json["enrichment_status"]["summary_source"] == "llm"
    assert article.metadata_json["enrichment_status"]["llm_summary_used"] is True


def test_enrich_batch_summarizes_multiple_articles_in_one_llm_call(
    db_session: Session,
    monkeypatch,
) -> None:
    monkeypatch.setenv("LLM_BATCH_MAX_ITEMS", "10")
    monkeypatch.setenv("LLM_BATCH_MAX_PROMPT_CHARS", "10000")
    monkeypatch.setenv("LLM_ARTICLE_EXCERPT_CHARS", "3000")
    get_settings.cache_clear()
    source = Source(
        id="source-1",
        name="Source",
        platform="rss",
        source_type="news-org",
        feed_url="https://example.test/feed.xml",
    )
    raw_items = []
    articles = []
    for index, title in enumerate(
        [
            "Military technology attack update",
            "Health officials report virus outbreak",
        ],
        start=1,
    ):
        raw_item = RawItem(
            id=f"raw-{index}",
            source=source,
            external_id=f"item-{index}",
            url=f"https://example.test/item-{index}",
            content_hash=f"hash-{index}",
            fetched_at=datetime.now(UTC),
            payload_storage_uri=f"memory://item-{index}",
            payload_content_type="application/xml",
            trace_id="trace-1",
        )
        raw_items.append(raw_item)
        articles.append(
            Article(
                id=f"article-{index}",
                raw_item=raw_item,
                source=source,
                title=title,
                content=(
                    f"{title} described a distinct high value news development "
                    f"with enough detail for intelligence summary number {index}."
                ),
                fetched_at=raw_item.fetched_at,
                verification_status="unverified",
            )
        )
    db_session.add_all(articles)
    db_session.commit()

    llm = BatchRecordingLLM()

    @contextmanager
    def test_session_factory():
        yield db_session

    service = EnrichmentService(test_session_factory)
    service._llm_service = llm

    enriched = service.enrich_batch([article.id for article in articles])

    assert enriched == ["article-1", "article-2"]
    assert len(llm.batch_inputs) == 1
    assert {item["id"] for item in llm.batch_inputs[0]} == {"article-1", "article-2"}
    assert db_session.get(Article, "article-1").summary == "summary: Military technology attack update"
    assert db_session.get(Article, "article-2").summary == "summary: Health officials report virus outbreak"
    assert db_session.get(Article, "article-1").metadata_json["enrichment_status"] == {
        "summary_source": "llm",
        "llm_summary_used": True,
        "llm_summary_allowed": True,
        "llm_entity_used": False,
        "duplicate_of_article_id": None,
    }
    get_settings.cache_clear()


def test_enrich_batch_splits_llm_requests_by_configured_budget(
    db_session: Session,
    monkeypatch,
) -> None:
    monkeypatch.setenv("LLM_BATCH_MAX_ITEMS", "1")
    monkeypatch.setenv("LLM_BATCH_MAX_PROMPT_CHARS", "10000")
    monkeypatch.setenv("LLM_ARTICLE_EXCERPT_CHARS", "120")
    monkeypatch.setenv("PREFILTER_SIMILARITY_THRESHOLD", "1.1")
    get_settings.cache_clear()

    source = Source(
        id="source-1",
        name="Source",
        platform="rss",
        source_type="news-org",
        feed_url="https://example.test/feed.xml",
    )
    articles = []
    for index in range(1, 3):
        raw_item = RawItem(
            id=f"raw-{index}",
            source=source,
            external_id=f"item-{index}",
            url=f"https://example.test/item-{index}",
            content_hash=f"hash-{index}",
            fetched_at=datetime.now(UTC),
            payload_storage_uri=f"memory://item-{index}",
            payload_content_type="application/xml",
            trace_id="trace-1",
        )
        articles.append(
            Article(
                id=f"article-{index}",
                raw_item=raw_item,
                source=source,
                title=f"Military technology attack update {index}",
                content=(
                    f"Distinct military technology attack update {index}. "
                    f"{'A' if index == 1 else 'B'}" * 1000
                ),
                fetched_at=raw_item.fetched_at,
                verification_status="unverified",
            )
        )
    db_session.add_all(articles)
    db_session.commit()

    llm = BatchRecordingLLM()

    @contextmanager
    def test_session_factory():
        yield db_session

    service = EnrichmentService(test_session_factory)
    service._llm_service = llm

    enriched = service.enrich_batch([article.id for article in articles])

    assert enriched == ["article-1", "article-2"]
    assert len(llm.batch_inputs) == 2
    assert all(len(batch) == 1 for batch in llm.batch_inputs)
    assert all(len(batch[0]["content"]) == 120 for batch in llm.batch_inputs)
    get_settings.cache_clear()


def test_enrich_batch_records_llm_error_when_batch_falls_back(
    db_session: Session,
) -> None:
    source = Source(
        id="source-1",
        name="Source",
        platform="rss",
        source_type="news-org",
        feed_url="https://example.test/feed.xml",
    )
    raw_item = RawItem(
        id="raw-1",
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
        id="article-1",
        raw_item=raw_item,
        source=source,
        title="Military technology attack update",
        content="Military technology attack update with enough detail for LLM policy.",
        fetched_at=raw_item.fetched_at,
        verification_status="unverified",
    )
    db_session.add(article)
    db_session.commit()

    @contextmanager
    def test_session_factory():
        yield db_session

    service = EnrichmentService(test_session_factory)
    service._llm_service = FailingBatchLLM()

    enriched = service.enrich_batch([article.id])
    article = db_session.get(Article, article.id)

    assert enriched == ["article-1"]
    assert article.summary == "Military technology attack update with enough detail for LLM policy."
    assert article.metadata_json["enrichment_status"]["summary_source"] == "fallback"
    assert article.metadata_json["enrichment_status"]["llm_summary_used"] is False
    assert article.metadata_json["enrichment_status"]["llm_summary_allowed"] is True
    assert article.metadata_json["enrichment_status"]["llm_error"] == (
        "TimeoutError: batch timed out"
    )


def test_enrich_article_skips_llm_entities_after_summary_failure(
    db_session: Session,
) -> None:
    source = Source(
        id="source-1",
        name="Source",
        platform="rss",
        source_type="news-org",
        feed_url="https://example.test/feed.xml",
    )
    raw_item = RawItem(
        id="raw-1",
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
        id="article-1",
        raw_item=raw_item,
        source=source,
        title="Unique government technology briefing",
        content="A unique government technology briefing described a new cyber policy.",
        fetched_at=raw_item.fetched_at,
        verification_status="unverified",
    )
    db_session.add(article)
    db_session.commit()

    llm = FailingSummaryLLM()
    # Ensure service uses the SAME session as the test
    @contextmanager
    def test_session_factory():
        yield db_session
    service = EnrichmentService(test_session_factory)
    service._llm_service = llm

    service.enrich_article(article.id)
    article = db_session.get(Article, article.id)

    assert llm.summarize_calls == 1
    assert llm.extract_entities_calls == 0
    assert article.summary == (
        "A unique government technology briefing described a new cyber policy."
    )
    assert article.metadata_json["enrichment_status"]["summary_source"] == "fallback"
    assert article.metadata_json["enrichment_status"]["llm_summary_used"] is False


def test_short_original_article_skips_llm_and_keeps_readable_summary(
    db_session: Session,
) -> None:
    source = Source(
        id="source-1",
        name="Source",
        platform="rss",
        source_type="news-org",
        feed_url="https://example.test/feed.xml",
    )
    raw_item = RawItem(
        id="raw-1",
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
        id="article-1",
        raw_item=raw_item,
        source=source,
        title="Brief note",
        content="Tiny update.",
        fetched_at=raw_item.fetched_at,
        verification_status="unverified",
    )
    db_session.add(article)
    db_session.commit()

    llm = RecordingLLM()
    # Ensure service uses the SAME session as the test for visibility
    @contextmanager
    def test_session_factory():
        yield db_session
    
    service = EnrichmentService(test_session_factory)
    service._llm_service = llm

    service.enrich_article(article.id)
    article = db_session.get(Article, article.id)

    assert llm.calls == []
    assert article.summary == "Tiny update."
    assert article.metadata_json["enrichment_status"]["summary_source"] == "fallback"
    assert article.metadata_json["enrichment_status"]["llm_summary_used"] is False
    from news_pulse.db.models import EnrichmentDecisionRecord

    decision = article.metadata_json["enrichment_decision"]
    assert decision["action"] == "show_original"
    assert decision["reason"] == "content_too_short"
    records = db_session.query(EnrichmentDecisionRecord).all()
    assert len(records) == 1
    assert records[0].article_id == article.id
    assert records[0].action == "show_original"
    assert records[0].allow_summary_llm is False


def test_create_summary_caps_llm_input_length(db_session: Session, monkeypatch) -> None:
    monkeypatch.setenv("LLM_ARTICLE_EXCERPT_CHARS", "300")
    get_settings.cache_clear()
    article = Article(
        id="article-1",
        raw_item_id="raw-1",
        source_id="source-1",
        title="Title",
        content="A" * 5000,
        fetched_at=datetime.now(UTC),
        verification_status="unverified",
    )
    llm = RecordingSummaryInputLLM()
    # Ensure service uses the SAME session as the test
    @contextmanager
    def test_session_factory():
        yield db_session
    service = EnrichmentService(test_session_factory)
    service._llm_service = llm

    service._create_summary(article)

    assert article.summary == "trimmed summary"
    assert len(llm.summary_inputs) == 1
    assert len(llm.summary_inputs[0]) == 300
    get_settings.cache_clear()


def test_duplicate_article_skips_full_content_fetch_and_llm_summary(
    db_session: Session,
) -> None:
    source = Source(
        id="source-1",
        name="Source",
        platform="rss",
        source_type="news-org",
        feed_url="https://example.test/feed.xml",
    )
    first_raw = RawItem(
        id="raw-1",
        source=source,
        external_id="item-1",
        url="https://example.test/item-1",
        content_hash="hash-1",
        fetched_at=datetime.now(UTC),
        payload_storage_uri="memory://item-1",
        payload_content_type="application/xml",
        trace_id="trace-1",
    )
    first = Article(
        id="article-1",
        raw_item=first_raw,
        source=source,
        title="Security incident reported",
        content="https://mirror.example.test/item-1",
        summary="Representative summary",
        url="https://example.test/item-1",
        canonical_url="https://example.test/item-1",
        fetched_at=first_raw.fetched_at,
        verification_status="unverified",
    )
    second_raw = RawItem(
        id="raw-2",
        source=source,
        external_id="item-2",
        url="https://mirror.example.test/item-1",
        content_hash="hash-2",
        fetched_at=datetime.now(UTC),
        payload_storage_uri="memory://item-2",
        payload_content_type="application/xml",
        trace_id="trace-2",
    )
    second = Article(
        id="article-2",
        raw_item=second_raw,
        source=source,
        title="Security incident reported",
        content="https://mirror.example.test/item-1",
        url="https://mirror.example.test/item-1",
        canonical_url="https://mirror.example.test/item-1",
        fetched_at=second_raw.fetched_at,
        verification_status="unverified",
    )
    db_session.add_all([first, second])
    db_session.commit()

    llm = RecordingLLM()
    # Ensure service uses the SAME session as the test for visibility
    @contextmanager
    def test_session_factory():
        yield db_session
    
    service = EnrichmentService(test_session_factory)
    service._llm_service = llm
    fetch_calls = 0

    def fake_fetch_full_content(article: Article) -> None:
        nonlocal fetch_calls
        fetch_calls += 1
        article.content = "Fetched content should not be needed."

    service._fetch_full_content = fake_fetch_full_content

    service.enrich_article(second.id)
    second = db_session.get(Article, second.id)

    assert fetch_calls == 0
    assert llm.calls == []
    assert second.duplicate_of_article_id == first.id
    assert second.summary == "Representative summary"
    assert second.metadata_json["enrichment_status"]["summary_source"] == "representative"
    assert second.metadata_json["enrichment_status"]["llm_summary_used"] is False


def test_extract_entities_ignores_duplicate_article_entity_links(
    db_session: Session,
) -> None:
    source = Source(
        id="source-1",
        name="Source",
        platform="rss",
        source_type="news-org",
        feed_url="https://example.test/feed.xml",
    )
    raw_item = RawItem(
        id="raw-1",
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
        id="article-1",
        raw_item=raw_item,
        source=source,
        title="South Korea update",
        content="South Korea said South Korea expects talks to continue.",
        fetched_at=raw_item.fetched_at,
        verification_status="unverified",
    )
    db_session.add(article)
    db_session.commit()

    class DuplicateEntityLLM:
        def is_available(self) -> bool:
            return True

        async def summarize(self, content: str) -> str:
            return "summary"

        async def extract_entities(self, content: str) -> dict[str, list[str]]:
            return {"country": ["South Korea"]}

    # Ensure service uses the SAME session as the test
    @contextmanager
    def test_session_factory():
        yield db_session
    service = EnrichmentService(test_session_factory)
    service._llm_service = DuplicateEntityLLM()

    service._extract_entities(article)
    db_session.commit()

    entities = db_session.execute(select(Entity)).scalars().all()
    links = db_session.execute(select(ArticleEntity)).scalars().all()

    assert [(entity.kind, entity.canonical_name) for entity in entities] == [("country", "South Korea")]
    assert len(links) == 1


def test_get_or_create_entity_recovers_from_concurrent_insert(tmp_path: Path) -> None:
    db_path = tmp_path / "entity-race.db"
    engine = create_engine(f"sqlite:///{db_path}")
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False)

    with session_factory() as session:
        service = EnrichmentService(session, use_llm=False)
        real_flush = session.flush
        injected = False

        def racing_flush(*args, **kwargs):  # type: ignore[no-untyped-def]
            nonlocal injected
            pending_entities = [
                obj
                for obj in session.new
                if isinstance(obj, Entity)
                and obj.kind == "country"
                and obj.canonical_name == "South Korea"
            ]
            if pending_entities and not injected:
                injected = True
                with session_factory() as other_session:
                    other_session.add(
                        Entity(
                            id="entity-existing",
                            kind="country",
                            canonical_name="South Korea",
                            aliases=[],
                            metadata_json={},
                        )
                    )
                    other_session.commit()
                raise IntegrityError("INSERT", {}, Exception("duplicate"))
            return real_flush(*args, **kwargs)

        session.flush = racing_flush  # type: ignore[method-assign]

        entity = service._get_or_create_entity("country", "South Korea")

        assert entity.id == "entity-existing"
        assert session.execute(select(Entity)).scalars().all()[0].canonical_name == "South Korea"
