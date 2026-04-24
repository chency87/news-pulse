"""Bluesky (AT Protocol) connector."""

import json
from datetime import UTC, datetime

import httpx

from news_pulse.connectors.base import (
    BaseConnector,
    ConfigurationError,
    ConnectorRawItem,
    ConnectorRegistry,
    FetchError,
    FetchResult,
)
from news_pulse.db.models import Source


@ConnectorRegistry.register("bluesky")
class BlueskyConnector(BaseConnector):
    """Fetch from Bluesky (AT Protocol)."""

    platform = "bluesky"

    def validate_config(self, source: Source) -> None:
        if not source.handle:
            raise ConfigurationError("Bluesky source requires handle")
        if not source.config.get("pds_url"):
            raise ConfigurationError("Bluesky source requires pds_url in config")

    async def fetch(self, source: Source, cursor: dict[str, object] | None = None) -> FetchResult:
        """Fetch posts from a Bluesky feed."""
        self.validate_config(source)

        handle = source.handle
        pds_url = source.config.get("pds_url", "https://public.api.bsky.app")
        feed_type = source.config.get("feed_type", "timeline")
        limit = source.config.get("limit", 20)

        client = await self._get_client()
        headers = {"Content-Type": "application/json"}
        if access_token := source.config.get("access_token"):
            headers["Authorization"] = f"Bearer {access_token}"

        if feed_type == "author":
            endpoint = f"{pds_url}/xrpc/app.bsky.feed.getAuthorFeed"
            params = {"actor": handle, "limit": limit}
        elif feed_type == "notifications":
            endpoint = f"{pds_url}/xrpc/app.bsky.notificationListNotifications"
            params = {"limit": limit}
        else:
            endpoint = f"{pds_url}/xrpc/app.bsky.feed.getTimeline"
            params = {"limit": limit}

        try:
            response = await client.get(endpoint, params=params, headers=headers)
            if response.status_code == 401:
                return FetchResult(
                    items=[],
                    cursor=cursor or {},
                    warnings=["Authentication required"],
                )
            response.raise_for_status()
        except httpx.HTTPStatusError as e:
            raise FetchError(f"Bluesky API request failed: {response.status_code}") from e

        fetched_at = datetime.now(UTC)
        data = response.json() if response.text else {}
        items: list[ConnectorRawItem] = []
        warnings: list[str] = []

        feed_items = data.get("feed", []) or data.get("notification", []) or []
        for i, post in enumerate(feed_items):
            post_data: dict[str, object] = {}
            if feed_type == "notifications":
                post_uri = post.get("uri")
                record = post.get("record", {})
            else:
                post_data = post.get("post", {})
                post_uri = post_data.get("uri")
                record = post_data.get("record") or post_data.get("value", {})

            content = record.get("text", "")
            if not content:
                warnings.append(f"Post {i} missing content")
                continue

            external_id = post_uri or f"{handle}:{i}"
            items.append(
                ConnectorRawItem(
                    external_id=external_id,
                    url=self._post_url(post_data, post_uri),
                    title=content[:100] if content else None,
                    payload=json.dumps(post).encode("utf-8"),
                    payload_content_type="application/json",
                    fetched_at=fetched_at,
                    metadata={
                        "author": handle,
                        "created_at": record.get("createdAt"),
                        "feed_type": feed_type,
                    },
                )
            )

        cursor = cursor or {}
        cursor["fetched_at"] = fetched_at.isoformat()
        cursor["count"] = len(items)
        return FetchResult(items=items, cursor=cursor, warnings=warnings)

    def _post_url(self, post_data: dict[str, object], post_uri: str | None) -> str | None:
        """Return a browser URL for an ATProto post when possible."""

        author = post_data.get("author")
        handle = author.get("handle") if isinstance(author, dict) else None
        if isinstance(handle, str) and post_uri:
            post_id = post_uri.rsplit("/", 1)[-1]
            return f"https://bsky.app/profile/{handle}/post/{post_id}"
        return post_uri


@ConnectorRegistry.register("atproto")
class ATProtocolConnector(BlueskyConnector):
    """Alias for AT Protocol connectors."""

    platform = "atproto"
