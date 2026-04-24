"""Event-driven pipeline using ZeroMQ.

This module provides an event bus and worker infrastructure for
async, decoupled message processing.
"""

import asyncio
import json
import logging
import random
import sqlite3
import time
from collections.abc import Callable
from typing import Any
from uuid import uuid4

import zmq
import zmq.asyncio

from news_pulse.broker.messages import (
    ArticleEnrichedPayload,
    ArticleNormalizedPayload,
    ClusterUpdatedPayload,
    RawItemCreatedPayload,
    ScoreUpdatedPayload,
    TrendUpdatedPayload,
    now_iso,
)
from news_pulse.config import get_settings

from news_pulse.broker.topics import Topics

logger = logging.getLogger(__name__)


def _bind_socket(socket: Any, address: str, role: str) -> None:
    """Bind a ZMQ socket with an operator-readable address conflict error."""

    try:
        socket.bind(address)
    except zmq.ZMQError as exc:
        if exc.errno == zmq.EADDRINUSE:
            raise RuntimeError(
                f"Cannot start {role}: address already in use at {address}. "
                "Another News Pulse process is probably already running; stop it "
                "before starting a new one."
            ) from exc
        raise


class Event:
    """Base event class for the event bus."""

    def __init__(
        self,
        topic: str,
        payload: dict[str, Any],
        trace_id: str | None = None,
        correlation_id: str | None = None,
    ) -> None:
        self.id = str(uuid4())
        self.topic = topic
        self.payload = payload
        self.trace_id = trace_id or str(uuid4())
        self.correlation_id = correlation_id
        self.timestamp = now_iso()

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "topic": self.topic,
            "payload": self.payload,
            "trace_id": self.trace_id,
            "correlation_id": self.correlation_id,
            "timestamp": self.timestamp,
        }


class EventBus:
    """ZeroMQ-based event forwarder supporting both Task Queue and Broadcaster patterns."""

    def __init__(
        self,
        bind_address: str | None = None,
        publish_address: str | None = None,
        tasks_address: str | None = None,
    ) -> None:
        settings = get_settings()
        self.transport = settings.broker_transport
        self.publish_address = publish_address or settings.zmq_ingest_bind
        self.bind_address = bind_address or settings.zmq_events_bind
        self.tasks_address = tasks_address or settings.zmq_tasks_bind
        
        self._context: zmq.asyncio.Context | None = None
        self._input_socket: zmq.asyncio.Socket | None = None
        self._pub_socket: zmq.asyncio.Socket | None = None
        self._tasks_socket: zmq.asyncio.Socket | None = None
        
        self._forward_task: asyncio.Task[None] | None = None
        self._running = False

    async def start(self) -> None:
        """Start the event bus."""
        self._context = zmq.asyncio.Context()
        
        # PULL input for all publishers
        self._input_socket = self._context.socket(zmq.PULL)
        self._input_socket.setsockopt(zmq.RCVHWM, 10000)
        _bind_socket(self._input_socket, self.publish_address, "event ingest")
        
        # PUB output for broadcasts (Alerts)
        self._pub_socket = self._context.socket(zmq.PUB)
        self._pub_socket.setsockopt(zmq.SNDHWM, 10000)
        _bind_socket(self._pub_socket, self.bind_address, "broadcast events")
        
        if self.transport != "redis":
            # PUSH output for ZMQ task processing. Redis transport routes tasks
            # by topic and only uses ZMQ for broadcast fan-out.
            self._tasks_socket = self._context.socket(zmq.PUSH)
            self._tasks_socket.setsockopt(zmq.SNDHWM, 10000)
            _bind_socket(self._tasks_socket, self.tasks_address, "pipeline tasks")

        self._running = True
        self._forward_task = asyncio.create_task(self._forward())
        logger.info(
            "Event bus started: "
            f"ingest={self.publish_address}, broadcasts={self.bind_address}, "
            f"tasks={self.tasks_address}"
        )

    async def stop(self) -> None:
        """Stop the event bus."""
        self._running = False
        if self._forward_task:
            self._forward_task.cancel()
        if self._input_socket:
            self._input_socket.close(linger=100)
        if self._pub_socket:
            self._pub_socket.close(linger=100)
        if self._tasks_socket:
            self._tasks_socket.close(linger=100)
        if self._context:
            self._context.term()
        logger.info("Event bus stopped")

    async def _forward(self) -> None:
        """Forward publisher messages based on topic type."""
        while self._running:
            try:
                topic_bytes, message_bytes = await self._input_socket.recv_multipart()
                topic = topic_bytes.decode()

                if Topics.is_broadcast(topic) or self._tasks_socket is None:
                    # Fan-out to all subscribers
                    try:
                        self._pub_socket.send_multipart(
                            [topic_bytes, message_bytes],
                            flags=zmq.NOBLOCK,
                        )
                    except zmq.Again:
                        logger.warning(f"Broadcast buffer full, dropping {topic}")
                else:
                    # Load-balance to one worker
                    try:
                        self._tasks_socket.send_multipart(
                            [topic_bytes, message_bytes],
                            flags=zmq.NOBLOCK,
                        )
                    except zmq.Again:
                        # For tasks, we really don't want to drop them.
                        # But to avoid deadlock, we wait a bit or use a small internal buffer.
                        # For now, just wait a tiny bit and retry once.
                        await asyncio.sleep(0.1)
                        try:
                            self._tasks_socket.send_multipart(
                                [topic_bytes, message_bytes],
                                flags=zmq.NOBLOCK,
                            )
                        except zmq.Again:
                            logger.error(f"Task buffer full, dropping {topic}")

            except zmq.ContextTerminated:
                break
            except Exception as e:
                if self._running:
                    logger.error(f"Event bus forwarding error: {e}")
                break


class EventWorker:
    """Base worker supporting both Task Queue (PULL) and Broadcast (SUB)."""

    def __init__(
        self,
        name: str,
        tasks_address: str | None = None,
        broadcast_address: str | None = None,
        topics: list[str] | None = None,
        event_concurrency: int = 10,
    ) -> None:
        settings = get_settings()
        self.name = name
        self.tasks_address = tasks_address or settings.zmq_tasks_bind
        self.broadcast_address = broadcast_address or settings.zmq_events_bind
        self.topics = topics or []
        self.transport = settings.broker_transport
        
        self._context: zmq.asyncio.Context | None = None
        self._task_socket: zmq.asyncio.Socket | None = None
        self._sub_socket: zmq.asyncio.Socket | None = None
        self._running = False
        self._handlers: dict[str, list[Callable[[Event], Any]]] = {}
        self._semaphore = asyncio.Semaphore(event_concurrency)
        self._running_tasks: set[asyncio.Task] = set()

    async def start(self) -> None:
        """Start the worker."""
        if self.transport == "redis":
            self._running = True
            logger.info(f"Worker '{self.name}' started (Redis transport)")
            return

        self._context = zmq.asyncio.Context()
        
        # Connect to task queue
        task_topics = [t for t in self.topics if not Topics.is_broadcast(t)]
        if task_topics:
            self._task_socket = self._context.socket(zmq.PULL)
            self._task_socket.setsockopt(zmq.RCVHWM, 10000)
            self._task_socket.connect(self.tasks_address)
            
        # Connect to broadcast bus
        sub_topics = [t for t in self.topics if Topics.is_broadcast(t)]
        if sub_topics:
            self._sub_socket = self._context.socket(zmq.SUB)
            self._sub_socket.setsockopt(zmq.RCVHWM, 10000)
            self._sub_socket.connect(self.broadcast_address)
            for topic in sub_topics:
                self._sub_socket.setsockopt_string(zmq.SUBSCRIBE, topic)

        self._running = True
        logger.info(f"Worker '{self.name}' started (ZMQ transport), topics: {self.topics}")

    async def stop(self) -> None:
        """Stop the worker."""
        self._running = False
        
        # Cancel and wait for all running message tasks
        if self._running_tasks:
            for task in self._running_tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*self._running_tasks, return_exceptions=True)
            self._running_tasks.clear()

        if self._task_socket:
            self._task_socket.close(linger=100)
        if self._sub_socket:
            self._sub_socket.close(linger=100)
        if self._context:
            self._context.term()
        logger.info(f"Worker '{self.name}' stopped")

    def register(self, topic: str, handler: Callable[[Event], Any]) -> None:
        """Register a handler for a topic."""
        if topic not in self._handlers:
            self._handlers[topic] = []
        self._handlers[topic].append(handler)

    async def run(self) -> None:
        """Run the event loop."""
        if not self._running:
            await self.start()

        if self.transport == "redis":
            await self._run_redis()
        else:
            await self._run_zmq()

    async def _run_zmq(self) -> None:
        """Run ZMQ message loop."""
        # We need to multiplex between task and sub sockets
        sockets = []
        if self._task_socket:
            sockets.append(self._task_socket)
        if self._sub_socket:
            sockets.append(self._sub_socket)

        if not sockets:
            logger.warning(f"Worker '{self.name}' has no sockets to listen on")
            return

        while self._running:
            try:
                # Use poller for multiplexing
                poller = zmq.asyncio.Poller()
                for s in sockets:
                    poller.register(s, zmq.POLLIN)
                
                events = await poller.poll(timeout=1000)
                for socket, mask in events:
                    if mask & zmq.POLLIN:
                        topic_bytes, message_bytes = await socket.recv_multipart()
                        
                        # Process each message in a separate task but bounded by semaphore
                        await self._semaphore.acquire()
                        async def _task_wrapper(t: str, m: str):
                            try:
                                await self._process_message(t, m)
                            finally:
                                self._semaphore.release()
                        
                        task = asyncio.create_task(_task_wrapper(topic_bytes.decode(), message_bytes.decode()))
                        self._running_tasks.add(task)
                        task.add_done_callback(self._running_tasks.discard)
                        
            except zmq.Again:
                continue
            except Exception as e:
                logger.error(f"Worker error: {e}")
                await asyncio.sleep(1)

    async def _run_redis(self) -> None:
        """Run Redis message loop (Tasks only, SUB still uses ZMQ)."""
        from news_pulse.broker.redis_state import PipelineCoordination
        coord = PipelineCoordination()
        
        task_topics = [t for t in self.topics if not Topics.is_broadcast(t)]
        
        while self._running:
            processed = False
            for topic in task_topics:
                payload = coord.dequeue(topic)
                if payload:
                    event_dict = {
                        "topic": topic,
                        "payload": payload,
                        "trace_id": f"redis:{uuid4()}",
                        "correlation_id": None,
                        "timestamp": now_iso(),
                    }
                    
                    await self._semaphore.acquire()
                    async def _task_wrapper(t: str, m: str):
                        try:
                            await self._process_message(t, m)
                        finally:
                            self._semaphore.release()
                    
                    task = asyncio.create_task(_task_wrapper(topic, json.dumps(event_dict)))
                    self._running_tasks.add(task)
                    task.add_done_callback(self._running_tasks.discard)
                    processed = True
            
            if not processed:
                await asyncio.sleep(0.5)

    async def _process_message(self, topic: str, message_json: str) -> None:
        """Parse and route message to handlers with retry for SQLite locks."""
        try:
            data = json.loads(message_json)
            event = Event(
                topic=topic,
                payload=data["payload"],
                trace_id=data.get("trace_id"),
                correlation_id=data.get("correlation_id"),
            )
            
            handlers = self._handlers.get(topic, [])
            for handler in handlers:
                max_retries = 3
                for attempt in range(max_retries + 1):
                    try:
                        await handler(event)
                        break  # Success
                    except sqlite3.OperationalError as e:
                        if "database is locked" in str(e) and attempt < max_retries:
                            # Exponential backoff with jitter
                            delay = (0.1 * (2**attempt)) + (random.random() * 0.1)
                            logger.warning(
                                f"Database locked for {topic}, retrying in {delay:.2f}s "
                                f"(attempt {attempt + 1}/{max_retries})"
                            )
                            await asyncio.sleep(delay)
                        else:
                            logger.error(f"Handler error on {topic}: {e}")
                            break
                    except Exception as e:
                        logger.error(f"Handler error on {topic}: {e}")
                        break
        except Exception as e:
            logger.error(f"Failed to process message: {e}")


class PipelineEventWorker(EventWorker):
    """Worker that processes pipeline events with batching for slow stages."""

    def __init__(
        self,
        name: str = "pipeline",
        tasks_address: str | None = None,
        topics: list[str] | None = None,
    ) -> None:
        topics = topics or [
            Topics.SOURCE_FETCH_REQUESTED,
            Topics.RAW_ITEM_CREATED,
            Topics.ARTICLE_NORMALIZED,
            Topics.ARTICLE_ENRICHED,
            Topics.CLUSTER_UPDATED,
            Topics.SCORE_UPDATED,
            Topics.TREND_UPDATED,
            Topics.ALERT_DELIVERY_REQUESTED,
        ]
        super().__init__(name, tasks_address, topics=topics)
        self._publisher: EventPublisher | None = None
        self._enrichment_enabled = Topics.ARTICLE_NORMALIZED in topics
        
        # Batching state
        from news_pulse.broker.redis_state import BatchSetBuffer
        self._enrich_buffer = BatchSetBuffer("enrichment")
        self._batch_task: asyncio.Task[None] | None = None
        self._batch_size_threshold = 10
        self._batch_time_threshold_seconds = 30.0
        self._last_batch_time = time.time()

    async def start(self) -> None:
        """Start worker, publisher, and batch processing loop."""
        await super().start()
        self._publisher = EventPublisher()
        self._publisher.start()
        if self._enrichment_enabled:
            self._batch_task = asyncio.create_task(self._batch_enrichment_loop())

    async def stop(self) -> None:
        """Stop worker and batch loop."""
        if self._batch_task:
            self._batch_task.cancel()
        if self._publisher:
            self._publisher.stop()
        await super().stop()

    async def _batch_enrichment_loop(self) -> None:
        """Background loop to process batches based on size or time lag."""
        while self._running:
            try:
                now = time.time()
                current_size = self._enrich_buffer.size()
                
                # Condition: threshold reached OR time lag expired (and buffer not empty)
                should_process = (
                    current_size >= self._batch_size_threshold or
                    (current_size > 0 and (now - self._last_batch_time) >= self._batch_time_threshold_seconds)
                )

                if should_process:
                    await self._process_enrichment_batch()
                    self._last_batch_time = now
                
                await asyncio.sleep(5.0) # Check every 5s
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Error in batch enrichment loop: {e}", exc_info=True)
                await asyncio.sleep(10.0)

    async def _process_enrichment_batch(self) -> None:
        """Process a coalesced batch of articles through the LLM."""
        queued_entries = self._enrich_buffer.pop_all()
        if not queued_entries:
            return

        priority_rank = {"T1": 3, "T2": 2, "T3": 1}
        article_priorities: dict[str, str] = {}
        for entry in queued_entries:
            article_id, _, priority = entry.partition("|")
            current = article_priorities.get(article_id, "T3")
            chosen = priority or "T2"
            if priority_rank.get(chosen, 0) >= priority_rank.get(current, 0):
                article_priorities[article_id] = chosen

        article_ids = list(article_priorities)
        if not article_ids:
            return

        logger.info(f"Processing enrichment batch of {len(article_ids)} articles")
        
        from news_pulse.enrichment.service import EnrichmentService
        from news_pulse.db.session import get_session
        
        service = EnrichmentService.create(get_session)
        
        # enrich_batch returns ids that were successfully processed
        # For simplicity in this event-driven flow, we'll process them and then
        # emit the enriched events.
        enriched_ids = await asyncio.to_thread(service.enrich_batch, article_ids)
        
        for article_id in enriched_ids:
            priority = article_priorities.get(article_id, "T2")
            await self._publish(
                Topics.ARTICLE_ENRICHED,
                {"article_id": article_id, "priority": priority},
                f"batch:{uuid4()}",
                priority=priority
            )

    async def _publish(
        self, 
        topic: str, 
        payload: dict[str, Any], 
        trace_id: str | None = None,
        priority: str = "T2"
    ) -> None:
        """Publish to next stage with priority support."""
        if self._publisher:
            self._publisher.publish(topic, payload, trace_id, priority=priority)

    async def handle_source_fetch_requested(self, event: Event) -> None:
        """Handle source.fetch.requested → fetch and publish raw items."""
        from news_pulse.pipeline.workers import handle_source_fetch_requested
        
        source_id = event.payload.get("source_id")
        if not source_id:
            logger.warning("source.fetch.requested event missing source_id")
            return

        try:
            await handle_source_fetch_requested(
                source_id,
                event.trace_id,
                event_publisher=self._publisher,
            )
        except Exception as e:
            logger.error(f"Error in handle_source_fetch_requested for {source_id}: {e}", exc_info=True)

    async def handle_raw_item_created(self, event: Event) -> None:
        """Handle raw.item.created → normalize."""
        from news_pulse.pipeline.workers import handle_raw_item_created
        from news_pulse.broker.messages import IngestionEventPayload
        
        payload = IngestionEventPayload(**event.payload)
        result = await asyncio.to_thread(handle_raw_item_created, payload)
        if result:
            await self._publish(
                Topics.ARTICLE_NORMALIZED, 
                result.model_dump(), 
                event.trace_id, 
                priority=payload.priority
            )

    async def handle_article_normalized(self, event: Event) -> None:
        """Handle article.normalized → trigger dashboard update AND buffer for enrichment."""
        payload = ArticleNormalizedPayload(**event.payload)
        
        # 1. Fast Path: Update dashboard immediately
        await self._publish(
            Topics.NEWS_LIST_UPDATED,
            payload.model_dump(),
            event.trace_id,
            priority="T1"
        )

        # 2. Batched Path: Enqueue for slow enrichment
        self._enrich_buffer.push(f"{payload.article_id}|{payload.priority}")

    async def handle_article_enriched(self, event: Event) -> None:
        """Handle article.enriched → cluster."""
        from news_pulse.pipeline.workers import handle_article_enriched
        payload = ArticleEnrichedPayload(**event.payload)
        result = await asyncio.to_thread(handle_article_enriched, payload)
        # Clustering aggregates articles, so we default to T2 for the cluster update
        await self._publish(
            Topics.CLUSTER_UPDATED, 
            result.model_dump(), 
            event.trace_id, 
            priority="T2"
        )

    async def handle_cluster_updated(self, event: Event) -> None:
        """Handle cluster.updated → score."""
        from news_pulse.pipeline.workers import handle_cluster_updated
        payload = ClusterUpdatedPayload(**event.payload)
        results = await asyncio.to_thread(handle_cluster_updated, payload)
        for result in results:
            await self._publish(Topics.SCORE_UPDATED, result.model_dump(), event.trace_id, priority="T2")
            
        # Also trigger alert evaluation for cluster
        for alert_id in await asyncio.to_thread(_evaluate_cluster_alerts, payload.cluster_id):
            await self._publish(Topics.ALERT_CREATED, {"alert_id": alert_id}, event.trace_id, priority="T1")
            await self._publish(
                Topics.ALERT_DELIVERY_REQUESTED,
                {"alert_id": alert_id},
                event.trace_id,
                priority="T1",
            )

    async def handle_score_updated(self, event: Event) -> None:
        """Handle score.updated -> trend."""
        from news_pulse.pipeline.workers import handle_score_updated
        payload = ScoreUpdatedPayload(**event.payload)
        results = await asyncio.to_thread(handle_score_updated, payload)
        for result in results:
            await self._publish(Topics.TREND_UPDATED, result.model_dump(), event.trace_id, priority="T2")

    async def handle_trend_updated(self, event: Event) -> None:
        """Handle trend.updated -> alert evaluation."""
        payload = TrendUpdatedPayload(**event.payload)
        for alert_id in await asyncio.to_thread(_evaluate_trend_alerts, payload.trend_snapshot_id):
            await self._publish(Topics.ALERT_CREATED, {"alert_id": alert_id}, event.trace_id, priority="T1")
            await self._publish(
                Topics.ALERT_DELIVERY_REQUESTED,
                {"alert_id": alert_id},
                event.trace_id,
                priority="T1",
            )

    async def handle_alert_delivery_requested(self, event: Event) -> None:
        """Handle alert.delivery.requested -> notify external channels."""
        from news_pulse.db.session import get_session
        from news_pulse.notifications.service import NotificationDispatcher
        
        alert_id = event.payload.get("alert_id")
        if not alert_id:
            return

        with get_session() as session:
            dispatcher = NotificationDispatcher(session)
            delivery_ids = await dispatcher.deliver_alert(alert_id)

        if delivery_ids:
            await self._publish(
                Topics.ALERT_DELIVERED,
                {"alert_id": alert_id, "delivery_ids": delivery_ids},
                event.trace_id,
                priority="T1",
            )

def _evaluate_cluster_alerts(cluster_id: str) -> list[str]:
    from news_pulse.alerts.service import AlertRuleEngine
    from news_pulse.db.session import get_session

    with get_session() as session:
        engine = AlertRuleEngine(session)
        alert_ids = engine.evaluate_cluster(cluster_id)
        return engine.suppress_duplicate_alerts(alert_ids)


def _evaluate_trend_alerts(trend_snapshot_id: str) -> list[str]:
    from news_pulse.alerts.service import AlertRuleEngine
    from news_pulse.db.session import get_session

    with get_session() as session:
        engine = AlertRuleEngine(session)
        alert_ids = engine.evaluate_trend(trend_snapshot_id)
        return engine.suppress_duplicate_alerts(alert_ids)


class EventPublisher:
    """Sync-friendly event publisher with support for ZMQ and Redis."""

    def __init__(self, connect_address: str | None = None) -> None:
        settings = get_settings()
        self.connect_address = connect_address or settings.zmq_ingest_bind
        self.transport = settings.broker_transport
        self._context: zmq.Context | None = None
        self._socket: zmq.Socket | None = None
        self._redis_coord = None

    def start(self) -> None:
        """Start publisher."""
        if self.transport == "redis":
            from news_pulse.broker.redis_state import PipelineCoordination
            self._redis_coord = PipelineCoordination()

        self._context = zmq.Context()
        self._socket = self._context.socket(zmq.PUSH)
        self._socket.setsockopt(zmq.SNDHWM, 10000)
        self._socket.connect(self.connect_address)

    def stop(self) -> None:
        """Stop publisher."""
        if self._socket:
            self._socket.close(linger=100)
        if self._context:
            self._context.term()

    def publish(
        self,
        topic: str,
        payload: dict[str, Any],
        trace_id: str | None = None,
        priority: str = "T2",
    ) -> None:
        """Publish an event with an optional priority tier (T1, T2, T3)."""
        if self.transport == "redis" and not Topics.is_broadcast(topic):
            if self._redis_coord:
                self._redis_coord.enqueue(topic, payload, priority=priority)
                return

        if not self._socket:
            # Fallback to ZMQ if Redis not selected or for broadcasts
            if not self._context:
                self.start()
            if not self._socket:
                raise RuntimeError("Publisher not started")

        event = Event(topic=topic, payload=payload, trace_id=trace_id)
        message = json.dumps(event.to_dict())
        try:
            self._socket.send_multipart(
                [topic.encode(), message.encode()],
                flags=zmq.NOBLOCK
            )
        except zmq.Again:
            logger.warning(f"Publisher buffer full, dropping {topic}")


__all__ = [
    "Event",
    "EventBus",
    "EventWorker",
    "PipelineEventWorker",
    "EventPublisher",
]
