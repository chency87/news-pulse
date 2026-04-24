import asyncio
from contextlib import contextmanager
from datetime import UTC, datetime

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from news_pulse.connectors.base import ConnectorRawItem, FetchError, FetchResult
from news_pulse.db.base import Base
from news_pulse.db.models import PipelineEvent, RawItem, Source, SourceFetchAttempt, SourceHealth
from news_pulse.ingestion.payload_store import FileSystemRawPayloadStore
from news_pulse.ingestion.service import IngestionService, RawPayloadStore


class MemoryPayloadStore(RawPayloadStore):
    def __init__(self) -> None:
        self.payloads: dict[str, bytes] = {}

    def put(self, raw_item_id: str, payload: bytes, content_type: str) -> str:
        self.payloads[raw_item_id] = payload
        return f"memory://{raw_item_id}"


class StaticConnector:
    platform = "rss"

    def __init__(self, items: list[ConnectorRawItem]) -> None:
        self.items = items

    def validate_config(self, source: Source) -> None:
        return None

    async def test(self, source: Source) -> FetchResult:
        return await self.fetch(source)

    async def fetch(self, source: Source, cursor: dict[str, object] | None = None) -> FetchResult:
        return FetchResult(items=self.items, cursor={"etag": "next"})


class FailingConnector(StaticConnector):
    async def fetch(self, source: Source, cursor: dict[str, object] | None = None) -> FetchResult:
        raise FetchError("upstream unavailable")


class RecordingPublisher:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, object], str | None, str]] = []

    def publish(
        self,
        topic: str,
        payload: dict[str, object],
        trace_id: str | None = None,
        priority: str = "T2",
    ) -> None:
        self.events.append((topic, payload, trace_id, priority))


def _source() -> Source:
    return Source(
        name="Example Feed",
        platform="rss",
        source_type="news-org",
        feed_url="https://example.test/feed.xml",
    )


def _item(payload: bytes, external_id: str | None = None) -> ConnectorRawItem:
    return ConnectorRawItem(
        external_id=external_id,
        url=None,
        payload=payload,
        payload_content_type="application/xml",
        fetched_at=datetime.now(UTC),
    )


def _runtime_trace_id(source_id: str, platform: str = "rss", prefix: str = "system") -> str:
    return f"{prefix}:{platform}:{source_id}:2026-04-19T05:55:28.470779+00:00"


def test_trace_id_columns_are_wide_enough_for_runtime_ids() -> None:
    example_trace_id = _runtime_trace_id("bf4fd89b-b5fb-46db-a170-693679d11127")

    assert len(example_trace_id) > 64
    assert RawItem.__table__.c.trace_id.type.length >= len(example_trace_id)
    assert SourceFetchAttempt.__table__.c.trace_id.type.length >= len(example_trace_id)
    assert PipelineEvent.__table__.c.trace_id.type.length >= len(example_trace_id)


def test_fetch_source_keeps_distinct_items_without_external_ids(db_session: Session) -> None:
    source = _source()
    db_session.add(source)
    db_session.commit()

    connector = StaticConnector([_item(b"<item>one</item>"), _item(b"<item>two</item>")])
    @contextmanager
    def test_session_factory():
        yield db_session

    service = IngestionService(
        session_factory=test_session_factory,
        connectors={"rss": connector},
        payload_store=MemoryPayloadStore(),
    )

    raw_items = asyncio.run(service.fetch_source(source.id, trace_id="trace-1"))

    assert len(raw_items) == 2
    persisted = db_session.execute(select(RawItem)).scalars().all()
    assert len(persisted) == 2
    assert {r.id for r in persisted} == {r.id for r in raw_items}


def test_fetch_source_is_idempotent_by_content_hash(db_session: Session) -> None:
    source = _source()
    db_session.add(source)
    db_session.commit()

    connector = StaticConnector([_item(b"<item>same</item>")])
    @contextmanager
    def test_session_factory():
        yield db_session

    service = IngestionService(
        session_factory=test_session_factory,
        connectors={"rss": connector},
        payload_store=MemoryPayloadStore(),
    )

    first_fetch = asyncio.run(service.fetch_source(source.id, trace_id="trace-1"))
    second_fetch = asyncio.run(service.fetch_source(source.id, trace_id="trace-2"))

    assert len(first_fetch) == 1
    assert second_fetch == []
    assert len(db_session.execute(select(RawItem)).scalars().all()) == 1


def test_fetch_source_commits_raw_items_with_session_factory(tmp_path) -> None:
    db_path = tmp_path / "ingestion.db"
    engine = create_engine(f"sqlite:///{db_path}")
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False)

    with session_factory() as session:
        source = _source()
        session.add(source)
        session.commit()
        source_id = source.id

    service = IngestionService(
        session_factory=session_factory,
        connectors={"rss": StaticConnector([_item(b"<item>persisted</item>")])},
        payload_store=MemoryPayloadStore(),
    )

    raw_items = asyncio.run(service.fetch_source(source_id, trace_id="trace-1"))

    assert len(raw_items) == 1
    with session_factory() as session:
        assert session.scalar(select(RawItem.id)) == raw_items[0].id
        attempt = session.execute(select(SourceFetchAttempt)).scalar_one()
        assert attempt.new_item_count == 1


def test_fetch_source_publishes_direct_ingestion_payload(db_session: Session) -> None:
    source = _source()
    db_session.add(source)
    db_session.commit()

    publisher = RecordingPublisher()
    connector = StaticConnector([_item(b"<item>direct</item>", external_id="story-direct")])

    @contextmanager
    def test_session_factory():
        yield db_session

    service = IngestionService(
        session_factory=test_session_factory,
        connectors={"rss": connector},
        payload_store=MemoryPayloadStore(),
        event_publisher=publisher,
    )

    raw_items = asyncio.run(service.fetch_source(source.id, trace_id="trace-direct"))

    assert len(raw_items) == 1
    assert len(publisher.events) == 1

    topic, payload, trace_id, priority = publisher.events[0]
    assert topic == "raw.item.created"
    assert trace_id == "trace-direct"
    assert priority == "T2"
    assert payload["source_id"] == source.id
    assert payload["raw_item_id"] == raw_items[0].id
    assert payload["content_hash"] == raw_items[0].content_hash
    assert payload["payload_storage_uri"] == raw_items[0].payload_storage_uri
    assert payload["payload_content_type"] == raw_items[0].payload_content_type
    assert payload["fetched_at"] == raw_items[0].fetched_at.isoformat()
    assert "payload" not in payload
    assert "type" not in payload
    assert "id" not in payload


def test_fetch_source_tolerates_duplicate_external_ids_in_one_batch(
    db_session: Session,
) -> None:
    source = _source()
    db_session.add(source)
    db_session.commit()

    connector = StaticConnector(
        [
            _item(b"<item>first</item>", external_id="story-1"),
            _item(b"<item>duplicate payload changed</item>", external_id="story-1"),
        ]
    )
    @contextmanager
    def test_session_factory():
        yield db_session

    service = IngestionService(
        session_factory=test_session_factory,
        connectors={"rss": connector},
        payload_store=MemoryPayloadStore(),
    )

    raw_items = asyncio.run(service.fetch_source(source.id, trace_id="trace-1"))

    assert len(raw_items) == 1
    assert len(db_session.execute(select(RawItem)).scalars().all()) == 1
    attempt = db_session.execute(select(SourceFetchAttempt)).scalar_one()
    assert attempt.status == "succeeded"
    assert attempt.item_count == 2
    assert attempt.new_item_count == 1


def test_fetch_source_updates_source_health(db_session: Session) -> None:
    source = _source()
    db_session.add(source)
    db_session.commit()

    connector = StaticConnector([_item(b"<item>one</item>")])
    @contextmanager
    def test_session_factory():
        yield db_session

    service = IngestionService(
        session_factory=test_session_factory,
        connectors={"rss": connector},
        payload_store=MemoryPayloadStore(),
    )

    asyncio.run(service.fetch_source(source.id, trace_id="trace-1"))

    health = db_session.execute(select(SourceHealth)).scalar_one()
    assert health.source_id == source.id
    assert health.last_success_at is not None
    assert health.last_failure_at is None
    assert health.last_item_count == 1
    assert health.cursor == {"etag": "next"}
    attempt = db_session.execute(select(SourceFetchAttempt)).scalar_one()
    assert attempt.source_id == source.id
    assert attempt.status == "succeeded"
    assert attempt.item_count == 1
    assert attempt.new_item_count == 1
    assert attempt.error_class is None


def test_fetch_source_records_failed_attempt(db_session: Session) -> None:
    source = _source()
    db_session.add(source)
    db_session.commit()
    @contextmanager
    def test_session_factory():
        yield db_session

    service = IngestionService(
        session_factory=test_session_factory,
        connectors={"rss": FailingConnector([])},
        payload_store=MemoryPayloadStore(),
    )

    with pytest.raises(FetchError):
        asyncio.run(service.fetch_source(source.id, trace_id="trace-fail"))

    attempt = db_session.execute(select(SourceFetchAttempt)).scalar_one()
    assert attempt.source_id == source.id
    assert attempt.status == "failed"
    assert attempt.trace_id == "trace-fail"
    assert attempt.error_class == "FetchError"


def test_fetch_source_persists_long_runtime_trace_ids(db_session: Session) -> None:
    source = _source()
    db_session.add(source)
    db_session.commit()

    trace_id = _runtime_trace_id(source.id)
    connector = StaticConnector([_item(b"<item>one</item>")])
    @contextmanager
    def test_session_factory():
        yield db_session

    service = IngestionService(
        session_factory=test_session_factory,
        connectors={"rss": connector},
        payload_store=MemoryPayloadStore(),
    )

    raw_items = asyncio.run(service.fetch_source(source.id, trace_id=trace_id))

    assert len(raw_items) == 1
    persisted_raw_item = db_session.get(RawItem, raw_items[0].id)
    assert persisted_raw_item is not None
    assert persisted_raw_item.trace_id == trace_id

    attempt = db_session.execute(select(SourceFetchAttempt)).scalar_one()
    assert attempt.trace_id == trace_id


def test_cli_fetch_normalization_creates_articles(db_session: Session, tmp_path) -> None:
    from news_pulse.cli import _normalize_raw_items, _unprocessed_raw_items
    from news_pulse.db.models import Article

    source = _source()
    db_session.add(source)
    db_session.commit()

    payload = (
        b"{'title': 'Dashboard Story', 'summary': 'A fetched story for Live Wire.', "
        b"'link': 'https://example.test/story'}"
    )
    connector = StaticConnector(
        [
            ConnectorRawItem(
                external_id="story-1",
                url="https://example.test/story",
                payload=payload,
                payload_content_type="application/python-feedparser-entry",
                fetched_at=datetime.now(UTC),
            )
        ]
    )
    @contextmanager
    def test_session_factory():
        yield db_session

    service = IngestionService(
        session_factory=test_session_factory,
        connectors={"rss": connector},
        payload_store=FileSystemRawPayloadStore(str(tmp_path)),
    )

    asyncio.run(service.fetch_source(source.id, trace_id="trace-1"))
    article_ids = _normalize_raw_items(db_session, _unprocessed_raw_items(db_session, source.id))

    assert len(article_ids) == 1
    article = db_session.get(Article, article_ids[0])
    assert article is not None
    assert article.title == "Dashboard Story"
    assert _unprocessed_raw_items(db_session, source.id) == []


def test_normalization_collapses_repeated_summary_sentences(
    db_session: Session,
    tmp_path,
) -> None:
    from news_pulse.cli import _normalize_raw_items, _unprocessed_raw_items
    from news_pulse.db.models import Article

    source = _source()
    db_session.add(source)
    db_session.commit()

    repeated = (
        "Security officials reported a major alert near the border. "
        "Security officials reported a major alert near the border. "
        "Emergency response teams remain on standby."
    )
    payload = (
        "{'title': 'Repeated Story', "
        f"'summary': '{repeated}', "
        "'link': 'https://example.test/repeated'}"
    ).encode("utf-8")
    connector = StaticConnector(
        [
            ConnectorRawItem(
                external_id="story-repeated",
                url="https://example.test/repeated",
                payload=payload,
                payload_content_type="application/python-feedparser-entry",
                fetched_at=datetime.now(UTC),
            )
        ]
    )

    @contextmanager
    def test_session_factory():
        yield db_session

    service = IngestionService(
        session_factory=test_session_factory,
        connectors={"rss": connector},
        payload_store=FileSystemRawPayloadStore(str(tmp_path)),
    )

    asyncio.run(service.fetch_source(source.id, trace_id="trace-1"))
    article_ids = _normalize_raw_items(db_session, _unprocessed_raw_items(db_session, source.id))

    article = db_session.get(Article, article_ids[0])
    assert article is not None
    assert article.content == (
        "Security officials reported a major alert near the border. "
        "Emergency response teams remain on standby."
    )


def test_fetch_source_wraps_httpx_errors(db_session: Session) -> None:
    import httpx
    source = Source(
        name="OSINT News",
        platform="rss",
        source_type="news-org",
        feed_url="https://osint.news/feed.xml",
    )
    db_session.add(source)
    db_session.commit()
    db_session.refresh(source)

    class HttpxFailingConnector:
        platform = "rss"
        async def fetch(self, source, cursor=None):
            raise httpx.ConnectTimeout("Connection timed out", request=httpx.Request("GET", source.feed_url))

    @contextmanager
    def test_session_factory():
        yield db_session

    service = IngestionService(
        session_factory=test_session_factory,
        connectors={"rss": HttpxFailingConnector()},
        payload_store=MemoryPayloadStore(),
    )

    with pytest.raises(FetchError) as exc_info:
        asyncio.run(service.fetch_source(source.id, trace_id="trace-fail", force=True))
    
    assert "HTTP error fetching source" in str(exc_info.value)
    
    attempt = db_session.execute(select(SourceFetchAttempt)).scalar_one()
    assert attempt.status == "failed"
    assert attempt.error_class == "FetchError"


def test_handle_source_fetch_requested_graceful_failure() -> None:
    from unittest.mock import MagicMock, patch
    from news_pulse.pipeline.workers import handle_source_fetch_requested

    with patch("news_pulse.pipeline.workers.IngestionService.create") as mock_create:
        mock_service = MagicMock()
        mock_service.fetch_source.side_effect = FetchError("Mocked fetch error")
        mock_create.return_value = mock_service
        
        result = asyncio.run(handle_source_fetch_requested("test-source", "trace-123"))
        assert result == []
