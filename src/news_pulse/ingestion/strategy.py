"""Data collection strategies (polling vs. event-driven)."""

import asyncio
import logging
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from datetime import datetime, UTC
from typing import Any, Union

from sqlalchemy.orm import Session

from news_pulse.connectors.base import BaseConnector, ConnectorRawItem
from news_pulse.db.models import Source, SourceHealth
from news_pulse.broker.redis_state import SourceFetchCoordinator

logger = logging.getLogger(__name__)


class CollectionStrategy(ABC):
    """Abstract strategy for collecting raw data from sources."""

    @abstractmethod
    async def collect(self, source: Source) -> AsyncIterator[Union[ConnectorRawItem, dict[str, Any]]]:
        """Collect items from the given source and yield them.
        
        Yields ConnectorRawItem for each new item, and may yield a dict to update the source cursor.
        """
        yield  # type: ignore


class PollingStrategy(CollectionStrategy):
    """Periodic fetch strategy for pulling data from APIs and feeds."""

    def __init__(self, connector: BaseConnector, coordinator: SourceFetchCoordinator | None = None):
        self.connector = connector
        self.coordinator = coordinator or SourceFetchCoordinator()

    async def collect(self, source: Source) -> AsyncIterator[Union[ConnectorRawItem, dict[str, Any]]]:
        """Fetch items using the source connector's polling implementation."""
        
        # Check if another worker is already fetching this source
        if not self.coordinator.attempt_fetch(source.id):
            logger.debug("Source %s already being fetched by another worker", source.id)
            return

        try:
            # We get the cursor from health which we'll assume is already loaded or we'll fetch
            cursor = source.health.cursor if source.health else None
            
            result = await self.connector.fetch(source, cursor=cursor)
            
            for item in result.items:
                yield item
                
            # Yield the final cursor for the service to record
            yield result.cursor
                
        finally:
            self.coordinator.complete_fetch(source.id)


class StreamingStrategy(CollectionStrategy):
    """Event-driven strategy for receiving data via webhooks or persistent connections."""

    def __init__(self, connector: BaseConnector):
        self.connector = connector

    async def collect(self, source: Source) -> AsyncIterator[Union[ConnectorRawItem, dict[str, Any]]]:
        """Stream items from the connector's streaming implementation."""
        
        # For connectors that support streaming (e.g., Telegram, Webhooks)
        if hasattr(self.connector, "stream"):
            async for item in self.connector.stream(source): # type: ignore
                yield item
        else:
            # Fallback to single fetch if streaming not supported
            result = await self.connector.fetch(source)
            for item in result.items:
                yield item
            yield result.cursor
