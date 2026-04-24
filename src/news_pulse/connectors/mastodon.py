"""Mastodon connector."""

import json
import re
from datetime import UTC, datetime
from typing import Any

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


@ConnectorRegistry.register("mastodon")
class MastodonConnector(BaseConnector):
    """Fetch statuses from Mastodon instances."""

    platform = "mastodon"

    def validate_config(self, source: Source) -> None:
        if not source.handle:
            raise ConfigurationError("Mastodon source requires handle")
        if not source.config.get("instance_url"):
            raise ConfigurationError("Mastodon source requires instance_url in config")

    async def fetch(self, source: Source, cursor: dict[str, object] | None = None) -> FetchResult:
        """Fetch statuses from a Mastodon account."""
        self.validate_config(source)

        handle = source.handle
        instance_url = source.config.get("instance_url")
        timeline = source.config.get("timeline", "home")
        limit = source.config.get("limit", 20)

        client = await self._get_client()

        account_endpoint = f"{instance_url}/api/v1/accounts/lookup"
        try:
            account_resp = await client.get(account_endpoint, params={"acct": handle})
            account_resp.raise_for_status()
            account_data = account_resp.json()
            account_id = account_data.get("id")
        except httpx.HTTPStatusError:
            raise FetchError(f"Failed to resolve account: {handle}") from None

        if timeline == "direct":
            endpoint = f"{instance_url}/api/v1/directories"
            params = {"limit": limit}
        else:
            endpoint = f"{instance_url}/api/v1/accounts/{account_id}/statuses"
            params = {"limit": limit}

        response = await client.get(endpoint, params=params)
        response.raise_for_status()

        fetched_at = datetime.now(UTC)
        statuses = response.json() if response.text else []
        items: list[ConnectorRawItem] = []
        warnings: list[str] = []
        
        since_ts = cursor.get("since_timestamp") if cursor else None
        max_ts = since_ts

        for status in statuses:
            # Handle timestamps
            item_ts = None
            created_at_str = status.get("created_at")
            if created_at_str:
                try:
                    dt = datetime.fromisoformat(created_at_str.replace("Z", "+00:00"))
                    item_ts = int(dt.timestamp())
                except ValueError:
                    pass
                    
            if since_ts and item_ts and item_ts <= since_ts:
                continue
                
            if item_ts and (max_ts is None or item_ts > max_ts):
                max_ts = item_ts

            content = status.get("content", "")
            if not content:
                warnings.append("Status missing content")
                continue

            status_id = status.get("id")
            url = status.get("url")

            items.append(
                ConnectorRawItem(
                    external_id=str(status_id),
                    url=url,
                    title=self._strip_html(content)[:100],
                    payload=json.dumps(status).encode("utf-8"),
                    payload_content_type="application/json",
                    fetched_at=fetched_at,
                    metadata={
                        "account": handle,
                        "created_at": status.get("created_at"),
                        "timestamp": item_ts,
                        "favorites": status.get("favourites_count", 0),
                        "reblogs": status.get("reblogs_count", 0),
                    },
                )
            )

        new_cursor: dict[str, Any] = {
            "since_timestamp": max_ts,
            "fetched_at": fetched_at.isoformat(),
            "count": len(items),
        }
        return FetchResult(items=items, cursor=new_cursor, warnings=warnings)

    def _strip_html(self, html: str) -> str:
        """Strip HTML tags from content."""
        return re.sub(r"<[^>]+>", "", html)