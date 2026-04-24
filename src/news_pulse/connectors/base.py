"""Source connector base and registry.

Provides a pluggable connector architecture supporting multiple platforms.
"""

from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol, runtime_checkable

import httpx

from news_pulse.db.models import Source


@dataclass(frozen=True)
class ConnectorRawItem:
    """Raw item returned by a source connector before persistence."""

    external_id: str | None
    url: str | None
    title: str | None = None
    payload: bytes = b""
    payload_content_type: str = "application/octet-stream"
    fetched_at: datetime = field(default_factory=datetime.now)
    metadata: dict[str, object] = field(default_factory=dict)


@dataclass(frozen=True)
class FetchResult:
    """Connector fetch result."""

    items: list[ConnectorRawItem]
    cursor: dict[str, object] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


class ConnectorError(Exception):
    """Base exception for connector errors."""


class ConfigurationError(ConnectorError):
    """Source configuration is invalid."""


class FetchError(ConnectorError):
    """Failed to fetch from source."""


@runtime_checkable
class SourceConnector(Protocol):
    """Interface every source connector must implement."""

    platform: str

    def validate_config(self, source: Source) -> None:
        """Validate source config and raise ConfigurationError when invalid."""
        ...

    async def test(self, source: Source) -> FetchResult:
        """Fetch a small sample to verify source configuration."""
        ...

    async def fetch(self, source: Source, cursor: dict[str, object] | None = None) -> FetchResult:
        """Fetch new raw items from the source."""
        ...

    async def stream(self, source: Source) -> AsyncIterator[ConnectorRawItem]:
        """Stream new raw items from the source (for event-driven platforms)."""
        ...
        yield  # type: ignore


class BaseConnector:
    """Base class for connectors with common functionality."""

    platform: str = "base"

    def __init__(self) -> None:
        self._client: httpx.AsyncClient | None = None

    async def stream(self, source: Source) -> AsyncIterator[ConnectorRawItem]:
        """Default stream - fallback to single fetch if not overridden."""
        result = await self.fetch(source)
        for item in result.items:
            yield item

    async def _get_client(self) -> httpx.AsyncClient:
        """Get or create HTTP client with proper headers."""
        if self._client is None:
            from news_pulse.config import get_settings
            settings = get_settings()
            timeout = settings.source_fetch_timeout_seconds
            
            # Use a slightly longer connect timeout than the default 3s if we have a larger total timeout
            connect_timeout = min(10.0, timeout) if timeout > 10.0 else min(timeout, 5.0)
            
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(timeout, connect=connect_timeout),
                follow_redirects=True,
                headers={
                    "User-Agent": "NewsPulse/1.0 (OSINT Ingestion)",
                    "Accept": "*/*",
                },
            )
        return self._client

    async def close(self) -> None:
        """Close the HTTP client."""
        if self._client:
            await self._client.aclose()
            self._client = None

    def validate_config(self, source: Source) -> None:
        """Default validation - requires url or feed_url."""
        if not source.url and not source.feed_url:
            raise ConfigurationError(f"{self.platform} source requires url or feed_url")

    async def test(self, source: Source) -> FetchResult:
        """Default test - fetch a single item."""
        return await self.fetch(source, cursor=None)

    async def fetch(self, source: Source, cursor: dict[str, object] | None = None) -> FetchResult:
        """Default fetch - must be overridden."""
        raise NotImplementedError(f"{self.platform} connector must implement fetch()")


class ConnectorRegistry:
    """Registry for source connectors by platform."""

    _connectors: dict[str, type[BaseConnector]] = {}
    _instances: dict[str, BaseConnector] = {}

    @classmethod
    def register(cls, platform: str) -> type[BaseConnector]:
        """Decorator to register a connector class."""

        def decorator(connector_class: type[BaseConnector]) -> type[BaseConnector]:
            connector_class.platform = platform
            cls._connectors[platform] = connector_class
            return connector_class

        return decorator

    @classmethod
    def get(cls, platform: str) -> BaseConnector:
        """Get a connector instance for the platform."""
        if platform not in cls._instances:
            if platform not in cls._connectors:
                raise KeyError(f"No connector registered for platform: {platform}")
            cls._instances[platform] = cls._connectors[platform]()
        return cls._instances[platform]

    @classmethod
    def get_or_create(cls, platform: str) -> BaseConnector:
        """Get existing or create new connector instance."""
        if platform in cls._instances:
            return cls._instances[platform]
        if platform not in cls._connectors:
            raise KeyError(f"No connector registered for platform: {platform}")
        connector = cls._connectors[platform]()
        cls._instances[platform] = connector
        return connector

    @classmethod
    def list_platforms(cls) -> list[str]:
        """List all registered platforms."""
        return list(cls._connectors.keys())

    @classmethod
    def clear(cls) -> None:
        """Clear all registered connectors (for testing)."""
        cls._instances.clear()

    @classmethod
    def close_all(cls) -> None:
        """Close all connector HTTP clients."""
        import asyncio

        async def _close():
            for connector in cls._instances.values():
                await connector.close()

        try:
            asyncio.get_event_loop().run_until_complete(_close())
        except RuntimeError:
            pass
        cls._instances.clear()


# Registry instance for convenience
registry = ConnectorRegistry()
