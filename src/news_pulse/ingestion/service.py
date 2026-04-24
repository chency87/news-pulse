"""Ingestion orchestration service."""

from typing import Any, Callable, Generator
from collections.abc import Mapping, AsyncIterator
from datetime import datetime
from hashlib import sha256
from time import time
import logging
from contextlib import contextmanager

import httpx
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from news_pulse.config import get_settings
from news_pulse.connectors.base import (
    BaseConnector,
    ConfigurationError,
    ConnectorRawItem,
    ConnectorRegistry,
    FetchError,
)
from news_pulse.db.base import new_id, utcnow
from news_pulse.db.models import FetchTier, RawItem, Source, SourceFetchAttempt, SourceHealth
from news_pulse.ingestion.strategy import PollingStrategy, StreamingStrategy, CollectionStrategy
from news_pulse.broker.messages import IngestionEventPayload
from news_pulse.broker.topics import Topics

logger = logging.getLogger(__name__)


class RawPayloadStore:
    """Filesystem/object-storage boundary for raw payload bytes."""

    def put(self, raw_item_id: str, payload: bytes, content_type: str) -> str:
        """Persist payload and return a storage URI."""
        raise NotImplementedError

    def get(self, uri: str) -> bytes:
        """Retrieve stored payload."""
        raise NotImplementedError

    def exists(self, uri: str) -> bool:
        """Check if payload exists."""
        raise NotImplementedError


class IngestionService:
    """Fetch sources using adaptive strategies and emit unified events."""

    def __init__(
        self,
        session_factory: Callable[[], Session] | Session | None = None,
        connectors: Mapping[str, BaseConnector] | None = None,
        payload_store: RawPayloadStore | None = None,
        event_publisher: Any | None = None,
        session: Session | None = None,
    ) -> None:
        if session is not None:
            session_factory = session
        if session_factory is None:
            raise RuntimeError("IngestionService requires a session or session factory")
        if isinstance(session_factory, Session):
            self._fixed_session = session_factory
            self._session_factory_internal = None
        else:
            self._fixed_session = None
            self._session_factory_internal = session_factory

        self.connectors = connectors or {}
        self.payload_store = payload_store
        self.event_publisher = event_publisher

    @contextmanager
    def _get_session(self) -> Generator[Session, None, None]:
        """Managed surgical session access."""
        if self._fixed_session:
            yield self._fixed_session
        elif self._session_factory_internal:
            with self._session_factory_internal() as session:
                yield session
        else:
            raise RuntimeError("IngestionService initialized without session or factory")

    @property
    def session(self) -> Session:
        """Compatibility property for older methods that expect a single session."""
        if self._fixed_session:
            return self._fixed_session
        raise RuntimeError("Property .session is only available when initialized with a single session")

    @classmethod
    def create(
        cls,
        session_factory: Callable[[], Session] | Session,
        event_publisher: Any | None = None,
    ) -> "IngestionService":
        """Factory: create service with settings-driven payload storage."""
        settings = get_settings()
        store = cls._create_payload_store(settings.storage_mode)

        return cls(
            session_factory=session_factory,
            payload_store=store,
            event_publisher=event_publisher,
        )

    @staticmethod
    def _create_payload_store(mode: str) -> RawPayloadStore:
        """Create payload store based on storage mode."""
        if mode == "metadata_only":
            from news_pulse.ingestion.light_store import MetadataOnlyPayloadStore
            return MetadataOnlyPayloadStore()
        if mode == "standard":
            from news_pulse.ingestion.light_store import StandardPayloadStore
            return StandardPayloadStore()
        if mode == "full":
            from news_pulse.ingestion.payload_store import FileSystemRawPayloadStore
            return FileSystemRawPayloadStore()

        from news_pulse.ingestion.light_store import MetadataOnlyPayloadStore
        return MetadataOnlyPayloadStore()

    def _get_connector(self, platform: str) -> BaseConnector:
        """Get a connector for the platform, using registry if not injected."""
        if platform in self.connectors:
            return self.connectors[platform]
        return ConnectorRegistry.get(platform)

    def _get_strategy(self, source: Source, connector: BaseConnector) -> CollectionStrategy:
        """Adaptive strategy selection based on source configuration."""
        is_streaming = source.config.get("streaming", False) or source.platform in ["webhook", "telegram"]
        
        if is_streaming:
            return StreamingStrategy(connector)
        return PollingStrategy(connector)

    async def collect_and_emit(self, source_id: str, trace_id: str) -> int:
        """Unified entry point for data collection regardless of strategy."""
        items = await self.fetch_source(source_id, trace_id)
        return len(items)

    async def fetch_source(
        self,
        source_id: str,
        trace_id: str,
        max_items: int | None = None,
        force: bool = False,
    ) -> list[RawItem]:
        """Fetch one source and persist raw items using its adaptive strategy."""
        
        with self._get_session() as session:
            source = session.get(Source, source_id, options=[joinedload(Source.health)])
            if source is None:
                raise ValueError(f"Source not found: {source_id}")

            # Correctly pass source.id here
            health = self._get_or_create_health_session(session, source.id)
            connector = self._get_connector(source.platform)
            strategy = self._get_strategy(source, connector)
            
            # Record start
            started_at = utcnow()
            start_time = time()

        raw_items: list[RawItem] = []
        item_count = 0
        final_cursor = None

        try:
            # External I/O Phase (Strategy collect handles its own network calls)
            async for output in strategy.collect(source):
                if isinstance(output, dict):
                    # It's a cursor update
                    final_cursor = output
                    continue

                connector_item = output
                if max_items and len(raw_items) >= max_items:
                    break
                
                item_count += 1
                
                # Persist each item surgically
                raw_item = self._persist_raw_item_disconnected(source_id, connector_item, trace_id)
                if raw_item:
                    raw_items.append(raw_item)
                    self._emit_ingestion_event_disconnected(source_id, source.platform, source.fetch_tier, raw_item, connector_item, trace_id)

            # Record success
            latency_ms = int((time() - start_time) * 1000)
            with self._get_session() as session:
                h = self._get_or_create_health_session(session, source_id)
                
                h.last_success_at = utcnow()
                h.last_latency_ms = latency_ms
                h.last_item_count = item_count
                
                if final_cursor:
                    h.cursor = final_cursor
                
                self._record_fetch_attempt_session(
                    session,
                    source_id=source_id,
                    trace_id=trace_id,
                    status="succeeded",
                    started_at=started_at,
                    latency_ms=latency_ms,
                    item_count=item_count,
                    new_item_count=len(raw_items),
                    cursor=h.cursor or {},
                )
                session.commit()
            
        except (ConfigurationError, FetchError, httpx.HTTPError) as e:
            error_obj = e
            if isinstance(e, httpx.HTTPError):
                error_obj = FetchError(f"HTTP error fetching source: {e}")
            
            self._record_failure_disconnected(source_id, error_obj, trace_id, started_at, start_time)
            raise error_obj from (e if error_obj is not e else None)
        except Exception as e:
            self._record_failure_disconnected(source_id, e, trace_id, started_at, start_time)
            raise

        return raw_items

    def _record_failure_disconnected(self, source_id, e, trace_id, started_at, start_time):
        latency_ms = int((time() - start_time) * 1000)
        with self._get_session() as session:
            h = self._get_or_create_health_session(session, source_id)
            h.last_failure_at = utcnow()
            h.last_error_class = e.__class__.__name__
            h.last_error_message = str(e)
            
            self._record_fetch_attempt_session(
                session,
                source_id=source_id,
                trace_id=trace_id,
                status="failed",
                started_at=started_at,
                latency_ms=latency_ms,
                error_class=e.__class__.__name__,
                error_message=str(e),
            )
            session.commit()

    def _emit_ingestion_event_disconnected(
        self, 
        source_id: str,
        platform: str,
        fetch_tier: str,
        raw_item: RawItem, 
        connector_item: ConnectorRawItem,
        trace_id: str
    ) -> None:
        """Publish the direct raw-item payload expected by pipeline workers."""
        if not self.event_publisher:
            return

        priority = fetch_tier or "T2"

        payload = IngestionEventPayload(
            source_id=source_id,
            raw_item_id=raw_item.id,
            priority=priority,
            external_id=raw_item.external_id,
            url=raw_item.url,
            title=connector_item.title,
            content_hash=raw_item.content_hash,
            payload_storage_uri=raw_item.payload_storage_uri,
            payload_content_type=raw_item.payload_content_type,
            fetched_at=raw_item.fetched_at.isoformat(),
            metadata=connector_item.metadata
        )

        self.event_publisher.publish(
            Topics.RAW_ITEM_CREATED, 
            payload.model_dump(),
            trace_id=trace_id,
            priority=priority
        )

    async def fetch_sources_by_tier(
        self,
        tier: FetchTier,
        trace_id_prefix: str = "fetch",
    ) -> dict[str, list[RawItem]]:
        """Fetch all sources for a fetch tier."""
        with self._get_session() as session:
            sources = session.execute(
                select(Source).where(
                    Source.enabled,
                    Source.fetch_tier == tier.value,
                )
            ).scalars().all()
            source_ids = [s.id for s in sources]

        results: dict[str, list[RawItem]] = {}
        for sid in source_ids:
            # We don't have the platform here easily without keeping it in memory
            # but fetch_source will re-fetch the source record anyway.
            try:
                items = await self.fetch_source(sid, f"{trace_id_prefix}:{sid}")
                results[sid] = items
            except Exception:
                results[sid] = []
        return results

    async def test_source(self, source_id: str) -> tuple[bool, str]:
        """Test if a source can be fetched."""
        with self._get_session() as session:
            source = session.get(Source, source_id)
            if not source:
                return False, "Source not found"

            connector = self._get_connector(source.platform)
            try:
                connector.validate_config(source)
            except ConfigurationError as e:
                return False, str(e)

            try:
                result = await connector.test(source)
                if result.items:
                    return True, f"Fetched {len(result.items)} items"
                return True, "No new items"
            except FetchError as e:
                return False, str(e)
            except Exception as e:
                return False, f"Error: {e}"

    def _get_or_create_health_session(self, session: Session, source_id: str) -> SourceHealth:
        """Get or create source health record surgically."""
        health = session.execute(
            select(SourceHealth).where(SourceHealth.source_id == source_id)
        ).scalar_one_or_none()

        if health is not None:
            return health

        health = SourceHealth(source_id=source_id)
        try:
            with session.begin_nested():
                session.add(health)
                session.flush()
            return health
        except IntegrityError:
            return session.execute(
                select(SourceHealth).where(SourceHealth.source_id == source_id)
            ).scalar_one()

    def _persist_raw_item_disconnected(
        self,
        source_id: str,
        connector_item: ConnectorRawItem,
        trace_id: str,
    ) -> RawItem | None:
        """Persist a connector item as RawItem if not duplicate."""
        from news_pulse.broker.redis_state import DuplicateFilter

        content_hash = sha256(connector_item.payload).hexdigest()
        dup_filter = DuplicateFilter()

        # Fast path: check Redis duplicate filter first
        identity = connector_item.external_id or content_hash
        if dup_filter.is_duplicate(source_id, identity):
            return None

        with self._get_session() as session:
            # Slow path: check database to confirm
            duplicate_conditions = [RawItem.content_hash == content_hash]
            if connector_item.external_id is not None:
                duplicate_conditions.append(RawItem.external_id == connector_item.external_id)

            stmt = select(RawItem).where(
                RawItem.source_id == source_id,
                or_(*duplicate_conditions),
            )
            if session.execute(stmt).first():
                dup_filter.mark_seen(source_id, identity)
                return None

            if self.payload_store is None:
                raise RuntimeError("IngestionService requires a payload_store before fetching")

            raw_item_id = new_id()
            uri = self.payload_store.put(
                raw_item_id,
                connector_item.payload,
                connector_item.payload_content_type,
            )

            raw_item = RawItem(
                id=raw_item_id,
                source_id=source_id,
                external_id=connector_item.external_id,
                url=connector_item.url,
                content_hash=content_hash,
                fetched_at=connector_item.fetched_at,
                payload_storage_uri=uri,
                payload_content_type=connector_item.payload_content_type,
                trace_id=trace_id,
            )
            try:
                with session.begin_nested():
                    session.add(raw_item)
                    session.flush()
                session.commit()
                
                dup_filter.mark_seen(source_id, identity)
                # Expire the local object but return it (it's mostly used for its ID and attributes)
                session.expunge(raw_item)
                return raw_item
            except IntegrityError:
                dup_filter.mark_seen(source_id, identity)
                return None

    def _record_fetch_attempt_session(
        self,
        session: Session,
        source_id: str,
        trace_id: str,
        status: str,
        started_at: datetime,
        finished_at: datetime | None = None,
        latency_ms: int | None = None,
        item_count: int = 0,
        new_item_count: int = 0,
        error_class: str | None = None,
        error_message: str | None = None,
        cursor: dict[str, object] | None = None,
    ) -> None:
        """Persist one fetch attempt for operator-visible source history."""
        session.add(
            SourceFetchAttempt(
                source_id=source_id,
                trace_id=trace_id,
                status=status,
                started_at=started_at,
                finished_at=finished_at or utcnow(),
                latency_ms=latency_ms,
                item_count=item_count,
                new_item_count=new_item_count,
                error_class=error_class,
                error_message=error_message,
                cursor=cursor or {},
            )
        )
