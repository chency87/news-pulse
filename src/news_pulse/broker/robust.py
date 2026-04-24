"""Robust event worker with error handling, retries, and health checks."""

import asyncio
import json
import logging
import traceback
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

import zmq
import zmq.asyncio

from news_pulse.broker.messages import now_iso
from news_pulse.config import get_settings

logger = logging.getLogger(__name__)


@dataclass
class RetryConfig:
    """Configuration for retry behavior."""

    max_retries: int = 3
    base_delay_seconds: float = 1.0
    max_delay_seconds: float = 60.0
    exponential_backoff: bool = True


@dataclass
class WorkerMetrics:
    """Worker metrics for monitoring."""

    messages_processed: int = 0
    messages_succeeded: int = 0
    messages_failed: int = 0
    messages_retried: int = 0
    start_time: datetime = field(default_factory=datetime.now)

    def to_dict(self) -> dict[str, Any]:
        uptime = (datetime.now() - self.start_time).total_seconds()
        return {
            "messages_processed": self.messages_processed,
            "messages_succeeded": self.messages_succeeded,
            "messages_failed": self.messages_failed,
            "messages_retried": self.messages_retried,
            "success_rate": (
                self.messages_succeeded / self.messages_processed
                if self.messages_processed > 0
                else 0.0
            ),
            "uptime_seconds": uptime,
        }


class RobustEvent:
    """Event with error handling metadata."""

    def __init__(
        self,
        topic: str,
        payload: dict[str, Any],
        trace_id: str | None = None,
    ) -> None:
        from uuid import uuid4

        self.id = str(uuid4())
        self.topic = topic
        self.payload = payload
        self.trace_id = trace_id or str(uuid4())
        self.timestamp = now_iso()
        self.retry_count = 0
        self.error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "topic": self.topic,
            "payload": self.payload,
            "trace_id": self.trace_id,
            "timestamp": self.timestamp,
            "retry_count": self.retry_count,
            "error": self.error,
        }


class ErrorHandler:
    """Centralized error handling with retry logic."""

    def __init__(self, config: RetryConfig | None = None) -> None:
        self.config = config or RetryConfig()

    def should_retry(self, error: Exception, retry_count: int) -> bool:
        """Determine if error should trigger a retry."""
        if retry_count >= self.config.max_retries:
            return False

        retryable_errors = (
            ConnectionError,
            TimeoutError,
            asyncio.TimeoutError,
        )
        return isinstance(error, retryable_errors)

    def calculate_delay(self, retry_count: int) -> float:
        """Calculate delay before next retry."""
        if self.config.exponential_backoff:
            delay = self.config.base_delay_seconds * (2**retry_count)
        else:
            delay = self.config.base_delay_seconds

        return min(delay, self.config.max_delay_seconds)


class HealthChecker:
    """Worker health monitoring."""

    def __init__(self, worker_name: str) -> None:
        self.worker_name = worker_name
        self._healthy = True
        self._last_heartbeat = datetime.now()
        self._errors: list[dict[str, Any]] = []
        self._max_errors = 100

    def mark_healthy(self) -> None:
        """Mark worker as healthy."""
        self._healthy = True
        self._last_heartbeat = datetime.now()

    def mark_unhealthy(self, error: Exception) -> None:
        """Mark worker as unhealthy."""
        self._healthy = False
        self._errors.append({
            "error": str(error),
            "trace": traceback.format_exc(),
            "timestamp": datetime.now().isoformat(),
        })
        if len(self._errors) > self._max_errors:
            self._errors = self._errors[-self._max_errors:]

    def is_healthy(self) -> bool:
        """Check if worker is healthy."""
        if not self._healthy:
            return False

        if datetime.now() - self._last_heartbeat > timedelta(minutes=5):
            return False

        return True

    def get_status(self) -> dict[str, Any]:
        """Get worker health status."""
        return {
            "worker": self.worker_name,
            "healthy": self._healthy,
            "last_heartbeat": self._last_heartbeat.isoformat(),
            "error_count": len(self._errors),
            "recent_errors": self._errors[-5:],
        }


class RobustEventWorker:
    """Event worker with error handling, retries, and health checks."""

    def __init__(
        self,
        name: str,
        connect_address: str | None = None,
        topics: list[str] | None = None,
        retry_config: RetryConfig | None = None,
    ) -> None:
        settings = get_settings()
        self.name = name
        self.connect_address = connect_address or settings.zmq_events_bind
        self.topics = topics or []
        self.retry_config = retry_config or RetryConfig()
        self._context: zmq.asyncio.Context | None = None
        self._socket: zmq.asyncio.Socket | None = None
        self._running = False
        self._handlers: dict[str, list[Callable]] = {}
        self._error_handler = ErrorHandler(retry_config)
        self._health = HealthChecker(name)
        self._metrics = WorkerMetrics()

    async def start(self) -> None:
        """Start the worker."""
        self._context = zmq.asyncio.Context()
        self._socket = self._context.socket(zmq.SUB)
        self._socket.connect(self.connect_address)

        for topic in self.topics:
            self._socket.setsockopt_string(zmq.SUBSCRIBE, topic)

        self._running = True
        logger.info(f"Worker '{self.name}' started, subscribed to: {self.topics}")

    async def stop(self) -> None:
        """Gracefully stop the worker."""
        self._running = False
        if self._socket:
            self._socket.close(linger=0)
        if self._context:
            self._context.term()
        logger.info(f"Worker '{self.name}' stopped")
        logger.info(f"Metrics: {self._metrics.to_dict()}")

    def register(self, topic: str, handler: Callable[[RobustEvent], Any]) -> None:
        """Register a handler for a topic."""
        if topic not in self._handlers:
            self._handlers[topic] = []
        self._handlers[topic].append(handler)

    async def run(self) -> None:
        """Run the event loop with error handling."""
        if not self._running:
            await self.start()

        while self._running:
            try:
                topic, message = await asyncio.wait_for(
                    self._socket.recv_multipart(),
                    timeout=1.0,
                )
                topic = topic.decode()
                message = json.loads(message.decode())

                event = RobustEvent(
                    topic=message["topic"],
                    payload=message["payload"],
                    trace_id=message["trace_id"],
                )
                event.retry_count = message.get("retry_count", 0)

                await self._process_event(event)
                self._metrics.messages_processed += 1
                self._metrics.messages_succeeded += 1
                self._health.mark_healthy()

            except TimeoutError:
                continue
            except zmq.Again:
                continue
            except Exception as e:
                logger.error(f"Worker error: {e}")
                self._metrics.messages_failed += 1
                self._health.mark_unhealthy(e)

    async def _process_event(self, event: RobustEvent) -> None:
        """Process event with error handling."""
        handlers = self._handlers.get(event.topic, [])
        if not handlers:
            logger.warning(f"No handler for topic: {event.topic}")
            return

        for handler in handlers:
            try:
                await handler(event)
            except Exception as e:
                await self._handle_error(event, e)

    async def _handle_error(self, event: RobustEvent, error: Exception) -> None:
        """Handle error with retry logic."""
        logger.error(
            f"Error processing {event.topic}: {error}. "
            f"Retry {event.retry_count}/{self.retry_config.max_retries}"
        )

        if self._error_handler.should_retry(error, event.retry_count):
            event.retry_count += 1
            event.error = str(error)
            delay = self._error_handler.calculate_delay(event.retry_count)

            await asyncio.sleep(delay)

            logger.info(f"Retrying {event.topic} in {delay}s")
        else:
            logger.error(f"Max retries reached for {event.topic}: {error}")
            await self._move_to_dead_letter(event, error)
            self._metrics.messages_failed += 1

    async def _move_to_dead_letter(
        self,
        event: RobustEvent,
        error: Exception,
    ) -> None:
        """Move failed event to dead letter."""
        from news_pulse.db.session import get_session
        from news_pulse.pipeline.events import PipelineEventService

        with get_session() as session:
            service = PipelineEventService(session)
            service.move_to_dead_letter(
                event_id=event.id,
                error=str(error),
            )


def create_worker(
    name: str,
    topics: list[str],
    handlers: dict[str, Callable],
    retry_config: RetryConfig | None = None,
) -> RobustEventWorker:
    """Factory to create a configured worker."""
    worker = RobustEventWorker(
        name=name,
        topics=topics,
        retry_config=retry_config,
    )

    for topic, handler in handlers.items():
        worker.register(topic, handler)

    return worker


__all__ = [
    "RetryConfig",
    "WorkerMetrics",
    "RobustEvent",
    "ErrorHandler",
    "HealthChecker",
    "RobustEventWorker",
    "create_worker",
]