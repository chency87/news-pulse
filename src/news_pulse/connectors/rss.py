"""RSS/Atom feed connector."""

import json
import time
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

import feedparser  # type: ignore[import-untyped]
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


@ConnectorRegistry.register("rss")
class RSSConnector(BaseConnector):
    """Fetch RSS/Atom feed sources."""

    platform = "rss"

    async def fetch(self, source: Source, cursor: dict[str, object] | None = None) -> FetchResult:
        """Fetch and return feed entries as raw payloads."""
        self.validate_config(source)
        url = source.feed_url or source.url
        if not url:
            raise ConfigurationError("RSS source requires feed_url or url")

        headers: dict[str, str] = {}
        if cursor:
            if etag := cursor.get("etag"):
                headers["If-None-Match"] = str(etag)
            if last_modified := cursor.get("last_modified"):
                headers["If-Modified-Since"] = str(last_modified)

        client = await self._get_client()
        try:
            response = await client.get(url, headers=headers)
        except httpx.TimeoutException as e:
            raise FetchError(f"Timeout fetching RSS feed {url}: {e}") from e
        except httpx.HTTPError as e:
            raise FetchError(f"HTTP error fetching RSS feed {url}: {e}") from e

        if response.status_code == 304:
            return FetchResult(items=[], cursor=cursor or {})
        response.raise_for_status()

        parsed = feedparser.parse(response.content)
        fetched_at = datetime.now(UTC)
        warnings: list[str] = []
        items: list[ConnectorRawItem] = []
        
        since_ts = cursor.get("since_timestamp") if cursor else None
        max_ts = since_ts

        for entry in parsed.entries:
            # Handle timestamps
            entry_ts = None
            published_parsed = entry.get("published_parsed") or entry.get("updated_parsed")
            if published_parsed:
                import calendar
                entry_ts = calendar.timegm(published_parsed)
            
            # Skip if older than our cursor
            if since_ts and entry_ts and entry_ts <= since_ts:
                continue
                
            if entry_ts and (max_ts is None or entry_ts > max_ts):
                max_ts = entry_ts

            external_id = entry.get("id") or entry.get("guid") or entry.get("link")
            link = entry.get("link")

            title = entry.get("title", "")
            if not title:
                warnings.append(f"Entry missing title: {external_id}")
                title = "Untitled"

            content = entry.get("content") or entry.get("summary", "")
            if isinstance(content, list) and content:
                content = content[0].get("value", "")
            elif isinstance(content, dict):
                content = content.get("value", "")

            payload = self._serialize_entry(entry)
            items.append(
                ConnectorRawItem(
                    external_id=str(external_id) if external_id else None,
                    url=link,
                    title=str(title),
                    payload=payload,
                    payload_content_type="application/python-feedparser-entry",
                    fetched_at=fetched_at,
                    metadata={
                        "authors": entry.get("authors", []),
                        "published": entry.get("published"),
                        "updated": entry.get("updated"),
                        "timestamp": entry_ts,
                    },
                )
            )

        new_cursor: dict[str, Any] = {
            "etag": response.headers.get("ETag"),
            "last_modified": response.headers.get("Last-Modified"),
            "since_timestamp": max_ts,
            "fetched_count": len(items),
        }
        return FetchResult(items=items, cursor=new_cursor, warnings=warnings)

    def _serialize_entry(self, entry: Any) -> bytes:
        """Serialize a feedparser entry to bytes for storage."""
        return json.dumps(self._to_plain_data(entry)).encode("utf-8")

    def _to_plain_data(self, value: Any) -> Any:
        """Convert feedparser objects into JSON-safe Python data."""
        if isinstance(value, Mapping):
            return {str(k): self._to_plain_data(v) for k, v in value.items()}
        if isinstance(value, time.struct_time):
            return list(value)
        if isinstance(value, list | tuple):
            return [self._to_plain_data(v) for v in value]
        if isinstance(value, str | int | float | bool) or value is None:
            return value
        return str(value)

    def validate_config(self, source: Source) -> None:
        if not source.feed_url and not source.url:
            raise ConfigurationError("RSS source requires feed_url or url")
