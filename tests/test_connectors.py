"""Tests for connectors."""

import asyncio
import json

import httpx
import pytest

from news_pulse.connectors.base import (
    BaseConnector,
    ConfigurationError,
    ConnectorRawItem,
    ConnectorRegistry,
    FetchResult,
)
from news_pulse.db.models import Source


def _source(**kwargs) -> Source:
    return Source(
        name=kwargs.get("name", "Test Source"),
        platform=kwargs.get("platform", "rss"),
        source_type=kwargs.get("source_type", "news-org"),
        url=kwargs.get("url"),
        feed_url=kwargs.get("feed_url"),
        handle=kwargs.get("handle"),
        config=kwargs.get("config", {}),
    )


class TestConnectorRegistry:
    def test_register_and_get(self) -> None:
        class TestConnector(BaseConnector):
            platform = "test"

            async def fetch(self, source, cursor=None):
                return FetchResult(items=[])

        ConnectorRegistry.register("test")(TestConnector)

        connector = ConnectorRegistry.get("test")
        assert isinstance(connector, TestConnector)
        assert connector.platform == "test"

    def test_get_unknown_platform(self) -> None:
        with pytest.raises(KeyError) as exc_info:
            ConnectorRegistry.get("nonexistent")
        assert "No connector registered" in str(exc_info.value)

    def test_list_platforms(self) -> None:
        platforms = ConnectorRegistry.list_platforms()
        assert "rss" in platforms
        assert "web" in platforms

    def test_clear_instances(self) -> None:
        ConnectorRegistry.clear()
        assert len(ConnectorRegistry._instances) == 0


class TestBaseConnector:
    @pytest.fixture
    def connector(self) -> BaseConnector:
        class TestConnector(BaseConnector):
            platform = "test"

            async def fetch(self, source, cursor=None):
                return FetchResult(items=[])

        return TestConnector()

    def test_validate_config_requires_url_or_feed_url(self, connector: BaseConnector) -> None:
        source = _source(url=None, feed_url=None)
        with pytest.raises(ConfigurationError):
            connector.validate_config(source)

    def test_validate_config_with_url(self, connector: BaseConnector) -> None:
        source = _source(url="https://example.com")
        connector.validate_config(source)

    def test_validate_config_with_feed_url(self, connector: BaseConnector) -> None:
        source = _source(feed_url="https://example.com/feed.xml")
        connector.validate_config(source)

    def test_http_client_follows_redirects(self, connector: BaseConnector) -> None:
        async def _get_follow_redirects() -> bool:
            client = await connector._get_client()
            return client.follow_redirects

        try:
            assert asyncio.run(_get_follow_redirects()) is True
        finally:
            asyncio.run(connector.close())


class TestConnectorRawItem:
    def test_create_minimal(self) -> None:
        item = ConnectorRawItem(external_id="123", url="https://example.com")
        assert item.external_id == "123"
        assert item.url == "https://example.com"
        assert item.title is None
        assert item.payload == b""

    def test_create_full(self) -> None:
        from datetime import datetime
        item = ConnectorRawItem(
            external_id="123",
            url="https://example.com",
            title="Test Title",
            payload=b"content",
            payload_content_type="text/plain",
            fetched_at=datetime.now(),
            metadata={"key": "value"},
        )
        assert item.title == "Test Title"
        assert item.metadata["key"] == "value"


class TestFetchResult:
    def test_create_empty(self) -> None:
        result = FetchResult(items=[])
        assert result.items == []
        assert result.cursor == {}
        assert result.warnings == []

    def test_create_with_warnings(self) -> None:
        result = FetchResult(items=[], warnings=["Warning 1"])
        assert len(result.warnings) == 1


class TestRSSConnector:
    def test_serializes_feed_entry_as_json(self) -> None:
        from news_pulse.connectors.rss import RSSConnector

        connector = RSSConnector()
        payload = connector._serialize_entry(
            {
                "title": "Example Story",
                "summary": "Example summary",
                "link": "https://example.test/story",
            }
        )

        parsed = json.loads(payload.decode("utf-8"))
        assert parsed["title"] == "Example Story"
        assert parsed["summary"] == "Example summary"


class TestBlueskyConnector:
    def test_fetch_public_author_feed_uses_record_payload(self) -> None:
        from news_pulse.connectors.bluesky import BlueskyConnector

        def handler(request: httpx.Request) -> httpx.Response:
            assert request.url.host == "public.api.bsky.app"
            assert request.url.params["actor"] == "example.bsky.social"
            return httpx.Response(
                200,
                json={
                    "feed": [
                        {
                            "post": {
                                "uri": "at://did:example/app.bsky.feed.post/abc123",
                                "author": {"handle": "example.bsky.social"},
                                "record": {
                                    "text": "Breaking test post",
                                    "createdAt": "2026-04-19T00:00:00Z",
                                },
                            }
                        }
                    ]
                },
            )

        connector = BlueskyConnector()
        connector._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        source = _source(
            platform="bluesky",
            handle="example.bsky.social",
            config={"pds_url": "https://public.api.bsky.app", "feed_type": "author"},
        )

        try:
            result = asyncio.run(connector.fetch(source))
        finally:
            asyncio.run(connector.close())

        assert len(result.items) == 1
        assert result.items[0].title == "Breaking test post"
        assert result.items[0].url == "https://bsky.app/profile/example.bsky.social/post/abc123"
