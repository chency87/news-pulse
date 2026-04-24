"""Generic API connector for REST endpoints."""

import json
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


@ConnectorRegistry.register("api")
class APIConnector(BaseConnector):
    """Fetch from generic REST API endpoints."""

    platform = "api"

    async def fetch(self, source: Source, cursor: dict[str, object] | None = None) -> FetchResult:
        """Fetch from a REST API endpoint."""
        self.validate_config(source)
        url = source.url
        if not url:
            raise ConfigurationError("API source requires url")

        base_url = source.url.rstrip("/")
        endpoint = source.config.get("endpoint", "")
        full_url = f"{base_url.rstrip('/')}/{endpoint.lstrip('/')}"

        headers = source.config.get("headers", {})
        if isinstance(headers, str):
            headers = {}

        client = await self._get_client()
        params = source.config.get("params", {}) or {}

        try:
            response = await client.get(full_url, params=params, headers=headers)
            response.raise_for_status()
        except httpx.HTTPStatusError as e:
            raise FetchError(f"API request failed: {e.response.status_code}") from e

        fetched_at = datetime.now(UTC)
        content_type = response.headers.get("Content-Type", "")

        if "json" in content_type:
            data = response.json() if response.text else {}
        else:
            data = {"raw": response.text}

        items = [
            ConnectorRawItem(
                external_id=full_url,
                url=full_url,
                title=source.name,
                payload=json.dumps(data).encode("utf-8"),
                payload_content_type="application/json",
                fetched_at=fetched_at,
                metadata={
                    "status_code": response.status_code,
                    "content_type": content_type,
                },
            )
        ]

        new_cursor: dict[str, Any] = {
            "fetched_at": fetched_at.isoformat(),
            "status_code": response.status_code,
        }
        return FetchResult(items=items, cursor=new_cursor)

    def validate_config(self, source: Source) -> None:
        if not source.url:
            raise ConfigurationError("API source requires url")