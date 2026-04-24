"""Web/HTML scraping connector."""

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


@ConnectorRegistry.register("web")
class WebConnector(BaseConnector):
    """Fetch web pages as raw HTML."""

    platform = "web"

    async def fetch(self, source: Source, cursor: dict[str, object] | None = None) -> FetchResult:
        """Fetch a web page and return as raw HTML."""
        self.validate_config(source)
        url = source.url
        if not url:
            raise ConfigurationError("Web source requires url")

        client = await self._get_client()
        response = await client.get(url)
        response.raise_for_status()

        fetched_at = datetime.now(UTC)
        content_type = response.headers.get("Content-Type", "")

        if "text/html" in content_type:
            content = response.content
        else:
            content = response.text.encode("utf-8") if response.text else b""

        items = [
            ConnectorRawItem(
                external_id=url,
                url=url,
                title=source.name,
                payload=content,
                payload_content_type="text/html",
                fetched_at=fetched_at,
                metadata={"status_code": response.status_code},
            )
        ]

        new_cursor: dict[str, Any] = {
            "fetched_at": fetched_at.isoformat(),
            "status_code": response.status_code,
        }
        return FetchResult(items=items, cursor=new_cursor)

    def validate_config(self, source: Source) -> None:
        if not source.url:
            raise ConfigurationError("Web source requires url")