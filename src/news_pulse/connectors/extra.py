"""Additional connectors: webhook, manual, reddit, youtube."""

import json
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

from news_pulse.connectors.base import (
    BaseConnector,
    ConfigurationError,
    ConnectorRawItem,
    ConnectorRegistry,
    FetchResult,
)
from news_pulse.db.models import Source


@ConnectorRegistry.register("webhook")
class WebhookConnector(BaseConnector):
    """Receive inbound data via webhooks."""

    platform = "webhook"

    def __init__(self) -> None:
        super().__init__()
        self._handlers: list[Callable[[dict], Awaitable[list[ConnectorRawItem]]]] = []

    def validate_config(self, source: Source) -> None:
        webhook_secret = source.config.get("webhook_secret")
        if not webhook_secret:
            raise ConfigurationError("Webhook source requires webhook_secret in config")

    async def fetch(self, source: Source, cursor: dict[str, object] | None = None) -> FetchResult:
        """Webhooks are inbound-only, this returns empty for polling."""
        return FetchResult(items=[], cursor=cursor or {})

    def register_handler(
        self,
        handler: Callable[[dict], Awaitable[list[ConnectorRawItem]]],
    ) -> None:
        """Register a handler for webhook payloads."""
        self._handlers.append(handler)

    async def process_webhook(
        self,
        payload: dict[str, Any],
        source: Source,
    ) -> FetchResult:
        """Process an incoming webhook payload."""
        self.validate_config(source)

        fetched_at = datetime.now(UTC)
        items: list[ConnectorRawItem] = []

        for handler in self._handlers:
            try:
                handler_items = await handler(payload)
                items.extend(handler_items)
            except Exception:
                pass

        if not items:
            items.append(
                ConnectorRawItem(
                    external_id=payload.get("id") or payload.get("message_id"),
                    url=payload.get("url"),
                    title=payload.get("title") or payload.get("text", "")[:100],
                    payload=json.dumps(payload).encode("utf-8"),
                    payload_content_type="application/json",
                    fetched_at=fetched_at,
                    metadata={"source": "webhook"},
                )
            )

        cursor: dict[str, Any] = {
            "fetched_at": fetched_at.isoformat(),
            "count": len(items),
        }
        return FetchResult(items=items, cursor=cursor)


@ConnectorRegistry.register("manual")
class ManualConnector(BaseConnector):
    """For manually entered/edited content."""

    platform = "manual"

    def validate_config(self, source: Source) -> None:
        pass

    async def fetch(self, source: Source, cursor: dict[str, object] | None = None) -> FetchResult:
        """Manual sources have no automatic fetching."""
        return FetchResult(items=[], cursor=cursor or {})


@ConnectorRegistry.register("reddit")
class RedditConnector(BaseConnector):
    """Fetch posts from Reddit."""

    platform = "reddit"

    def validate_config(self, source: Source) -> None:
        if not source.handle:
            raise ConfigurationError("Reddit source requires subreddit or user in handle")
        if not source.config.get("user_agent"):
            raise ConfigurationError("Reddit source requires user_agent in config")

    async def fetch(self, source: Source, cursor: dict[str, object] | None = None) -> FetchResult:
        """Fetch posts from a subreddit or user."""
        self.validate_config(source)

        handle = source.handle or source.config.get("subreddit", "")
        instance_url = source.config.get("instance_url", "https://www.reddit.com")
        user_agent = source.config.get("user_agent", "NewsPulse/1.0")
        limit = source.config.get("limit", 25)

        if handle.startswith("r/"):
            handle = handle[2:]
        if handle.startswith("u/"):
            endpoint = f"{instance_url}/user/{handle}/submitted.json"
        else:
            endpoint = f"{instance_url}/r/{handle}/new.json"

        client = await self._get_client()
        headers = {"User-Agent": user_agent}

        response = await client.get(
            endpoint, params={"limit": limit, "raw_json": 1}, headers=headers
        )
        response.raise_for_status()

        fetched_at = datetime.now(UTC)
        data = response.json()
        children = data.get("data", {}).get("children", [])
        items: list[ConnectorRawItem] = []

        for child in children:
            post = child.get("data", {})
            title = post.get("title", "")
            if not title:
                continue

            permalink = post.get("permalink", "")
            items.append(
                ConnectorRawItem(
                    external_id=str(post.get("id")),
                    url=f"{instance_url}{permalink}" if permalink else None,
                    title=title,
                    payload=json.dumps(post).encode("utf-8"),
                    payload_content_type="application/json",
                    fetched_at=fetched_at,
                    metadata={
                        "subreddit": post.get("subreddit"),
                        "author": post.get("author"),
                        "score": post.get("score", 0),
                        "num_comments": post.get("num_comments", 0),
                        "created_utc": post.get("created_utc"),
                    },
                )
            )

        cursor: dict[str, Any] = {
            "fetched_at": fetched_at.isoformat(),
            "count": len(items),
        }
        return FetchResult(items=items, cursor=cursor)


@ConnectorRegistry.register("youtube")
class YouTubeConnector(BaseConnector):
    """Fetch videos/channels from YouTube."""

    platform = "youtube"

    def validate_config(self, source: Source) -> None:
        if not source.config.get("channel_id") and not source.handle:
            raise ConfigurationError("YouTube source requires channel_id or handle")

    async def fetch(self, source: Source, cursor: dict[str, object] | None = None) -> FetchResult:
        """Fetch latest videos from a YouTube channel."""
        self.validate_config(source)

        channel_id = source.config.get("channel_id") or source.handle
        api_key = source.config.get("api_key")
        max_results = source.config.get("max_results", 10)

        if not api_key:
            if source.feed_url:
                from news_pulse.connectors.rss import RSSConnector

                return await RSSConnector().fetch(source, cursor=cursor)
            return FetchResult(
                items=[],
                cursor=cursor or {},
                warnings=["YouTube requires api_key in config"],
            )

        client = await self._get_client()
        endpoint = "https://www.googleapis.com/youtube/v3/search"

        response = await client.get(
            endpoint,
            params={
                "key": api_key,
                "channelId": channel_id,
                "part": "snippet",
                "order": "date",
                "maxResults": max_results,
                "type": "video",
            },
        )
        response.raise_for_status()

        fetched_at = datetime.now(UTC)
        data = response.json()
        items: list[ConnectorRawItem] = []

        for item in data.get("items", []):
            snippet = item.get("snippet", {})
            video_id = item.get("id", {}).get("videoId")

            title = snippet.get("title", "")
            if not title:
                continue

            items.append(
                ConnectorRawItem(
                    external_id=video_id,
                    url=f"https://youtube.com/watch?v={video_id}",
                    title=title,
                    payload=json.dumps(item).encode("utf-8"),
                    payload_content_type="application/json",
                    fetched_at=fetched_at,
                    metadata={
                        "channel_id": channel_id,
                        "channel_title": snippet.get("channelTitle"),
                        "published_at": snippet.get("publishTime"),
                    },
                )
            )

        cursor: dict[str, Any] = {
            "fetched_at": fetched_at.isoformat(),
            "count": len(items),
        }
        return FetchResult(items=items, cursor=cursor)
