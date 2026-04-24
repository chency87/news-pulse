"""Local system supervisor for running News Pulse end-to-end."""

import asyncio
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol

import uvicorn
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from news_pulse.api.main import app
from news_pulse.broker.events import EventBus, EventPublisher, PipelineEventWorker
from news_pulse.broker.topics import Topics
from news_pulse.db.base import utcnow
from news_pulse.db.models import Alert, Article, NotificationDelivery
from news_pulse.db.session import get_session
from news_pulse.digest.service import DigestRunResult, DigestService
from news_pulse.ingestion.source_registry import SourceRegistry
from news_pulse.observability.logging import get_logger

log = get_logger("system-supervisor")


class RawItemPublisher(Protocol):
    """Publisher boundary used by the ingester loop."""

    def publish(
        self,
        topic: str,
        payload: dict[str, str],
        trace_id: str | None = None,
    ) -> None:
        """Publish an event payload."""


SessionFactory = Callable[[], AbstractContextManager[Session]]


PIPELINE_HANDLER_NAMES = {
    Topics.SOURCE_FETCH_REQUESTED: "handle_source_fetch_requested",
    Topics.RAW_ITEM_CREATED: "handle_raw_item_created",
    Topics.ARTICLE_NORMALIZED: "handle_article_normalized",
    Topics.ARTICLE_ENRICHED: "handle_article_enriched",
    Topics.CLUSTER_UPDATED: "handle_cluster_updated",
    Topics.SCORE_UPDATED: "handle_score_updated",
    Topics.TREND_UPDATED: "handle_trend_updated",
    Topics.ALERT_DELIVERY_REQUESTED: "handle_alert_delivery_requested",
}


@dataclass(frozen=True)
class IngestRunResult:
    """Summary of one ingester pass."""

    sources_seen: int
    raw_items_created: int
    events_published: int
    failures: int


@dataclass(frozen=True)
class PendingEnrichmentResult:
    """Summary of pending normalized articles republished for enrichment."""

    articles_seen: int
    events_published: int


@dataclass(frozen=True)
class PendingAlertDeliveryResult:
    """Summary of undelivered alerts republished for notification delivery."""

    alerts_seen: int
    events_published: int


@dataclass(frozen=True)
class PendingRecoveryResult:
    """Summary of startup recovery event publication."""

    enrichment: PendingEnrichmentResult
    alert_delivery: PendingAlertDeliveryResult


def _log_module_status(name: str, status: str, detail: str | None = None) -> None:
    """Log one runtime module status line for operator visibility."""

    log.info("Runtime module status", module=name, status=status, detail=detail)


def register_pipeline_handlers(worker: PipelineEventWorker) -> None:
    """Register the standard pipeline handlers on a worker."""

    for topic in worker.topics:
        handler_name = PIPELINE_HANDLER_NAMES.get(topic)
        if handler_name:
            worker.register(topic, getattr(worker, handler_name))


async def run_ingest_once(
    publisher: RawItemPublisher,
    session_factory: SessionFactory = get_session,
    trace_id_prefix: str = "system",
) -> IngestRunResult:
    """Request fetches for all enabled sources."""

    source_info: list[tuple[str, str, str]] = []
    with session_factory() as session:
        registry = SourceRegistry(session)
        sources = registry.list_enabled()
        source_info = [(s.id, s.name, s.platform) for s in sources]

    if not source_info:
        return IngestRunResult(0, 0, 0, 0)

    sources_seen = len(source_info)
    events_published = 0

    for source_id, name, platform in source_info:
        trace_id = f"{trace_id_prefix}:{platform}:{source_id}:{utcnow().isoformat()}"
        publisher.publish(
            Topics.SOURCE_FETCH_REQUESTED,
            {"source_id": source_id},
            trace_id,
        )
        events_published += 1
        
        # Yield to the event loop every 20 publications to keep the API responsive
        if events_published % 20 == 0:
            await asyncio.sleep(0)

    return IngestRunResult(
        sources_seen=sources_seen,
        raw_items_created=0,  # Unknown at request time
        events_published=events_published,
        failures=0,
    )


def publish_pending_article_normalized(
    publisher: RawItemPublisher,
    session_factory: SessionFactory = get_session,
    limit: int = 500,
    trace_id_prefix: str = "recovery",
) -> PendingEnrichmentResult:
    """Republish normalized articles that do not show enrichment metadata."""

    articles_seen = 0
    events_published = 0
    with session_factory() as session:
        articles = session.execute(
            select(Article).order_by(Article.fetched_at.desc()).limit(limit)
        ).scalars()
        for article in articles:
            articles_seen += 1
            metadata = article.metadata_json if isinstance(article.metadata_json, dict) else {}
            if metadata.get("prefilter"):
                continue
            publisher.publish(
                Topics.ARTICLE_NORMALIZED,
                {
                    "article_id": article.id,
                    "raw_item_id": article.raw_item_id,
                    "source_id": article.source_id,
                },
                f"{trace_id_prefix}:article:{article.id}:{utcnow().isoformat()}",
            )
            events_published += 1

    return PendingEnrichmentResult(
        articles_seen=articles_seen,
        events_published=events_published,
    )


def publish_pending_alert_created(
    publisher: RawItemPublisher,
    session_factory: SessionFactory = get_session,
    limit: int = 100,
    trace_id_prefix: str = "recovery",
) -> PendingAlertDeliveryResult:
    """Republish alert delivery tasks that have no delivery attempts yet."""

    alerts_seen = 0
    events_published = 0
    with session_factory() as session:
        alerts = session.execute(
            select(Alert).order_by(Alert.created_at.desc()).limit(limit)
        ).scalars()
        for alert in alerts:
            alerts_seen += 1
            has_delivery = session.execute(
                select(NotificationDelivery.id)
                .where(NotificationDelivery.alert_id == alert.id)
                .limit(1)
            ).scalar_one_or_none()
            if has_delivery or not alert.matched_rule_ids:
                continue
            publisher.publish(
                Topics.ALERT_DELIVERY_REQUESTED,
                {"alert_id": alert.id},
                f"{trace_id_prefix}:alert:{alert.id}:{utcnow().isoformat()}",
            )
            events_published += 1

    return PendingAlertDeliveryResult(
        alerts_seen=alerts_seen,
        events_published=events_published,
    )


def publish_pending_recovery(
    connect_address: str | None = None,
) -> PendingRecoveryResult:
    """Publish persisted work that may have lost broker events on prior shutdown."""

    publisher = EventPublisher(connect_address=connect_address)
    publisher.start()
    try:
        enrichment = publish_pending_article_normalized(publisher)
        alert_delivery = publish_pending_alert_created(publisher)
    finally:
        publisher.stop()

    return PendingRecoveryResult(
        enrichment=enrichment,
        alert_delivery=alert_delivery,
    )


def run_due_digests_blocking(now: datetime) -> list[DigestRunResult]:
    """Run due digests from a worker thread with its own session."""

    with get_session() as session:
        return asyncio.run(DigestService(session).run_due(now))


class SystemSupervisor:
    """Run API, dashboard, event bus, and split worker roles in one process."""

    def __init__(
        self,
        host: str = "0.0.0.0",
        port: int = 8000,
        ingest_interval_seconds: int = 300,
        digest_interval_seconds: int = 60,
        ingest_immediately: bool = True,
        bus_address: str | None = None,
        ingest_address: str | None = None,
        tasks_address: str | None = None,
        run_bus: bool = True,
        run_worker: bool = True,
    ) -> None:
        self.host = host
        self.port = port
        self.ingest_interval_seconds = ingest_interval_seconds
        self.digest_interval_seconds = digest_interval_seconds
        self.ingest_immediately = ingest_immediately
        self.bus_address = bus_address
        self.ingest_address = ingest_address
        self.tasks_address = tasks_address
        self.run_bus = run_bus
        self.run_worker = run_worker

    async def run(self) -> None:
        """Run all local system components until interrupted."""

        bus = None
        if self.run_bus:
            bus = EventBus(
                bind_address=self.bus_address, 
                publish_address=self.ingest_address,
                tasks_address=self.tasks_address
            )
            await bus.start()
            _log_module_status("event-bus", "started", self.tasks_address or "default")

        workers: list[PipelineEventWorker] = []
        worker_tasks: list[asyncio.Task[None]] = []
        if self.run_worker:
            worker_specs = [
                ("news-pulse-fetch", [Topics.SOURCE_FETCH_REQUESTED]),
                ("news-pulse-normalize", [Topics.RAW_ITEM_CREATED]),
                ("news-pulse-enrichment", [Topics.ARTICLE_NORMALIZED]),
                (
                    "news-pulse-pipeline",
                    [Topics.ARTICLE_ENRICHED, Topics.CLUSTER_UPDATED, Topics.SCORE_UPDATED, Topics.TREND_UPDATED],
                ),
                ("news-pulse-delivery", [Topics.ALERT_DELIVERY_REQUESTED]),
            ]
            for worker_name, worker_topics in worker_specs:
                worker = PipelineEventWorker(
                    name=worker_name,
                    tasks_address=self.tasks_address,
                    topics=worker_topics,
                )
                await worker.start()
                register_pipeline_handlers(worker)
                workers.append(worker)
                worker_tasks.append(asyncio.create_task(worker.run(), name=worker_name))
                _log_module_status(worker_name, "started", ",".join(worker_topics))

        publisher = EventPublisher(connect_address=self.ingest_address)
        publisher.start()
        _log_module_status("event-publisher", "started", self.ingest_address or "default")

        await asyncio.sleep(0.25)

        config = uvicorn.Config(
            app,
            host=self.host,
            port=self.port,
            log_level="info",
        )
        server = uvicorn.Server(config)
        
        # Override signal handlers to ensure we control the shutdown
        server.install_signal_handlers = lambda: None

        display_host = "127.0.0.1" if self.host in {"0.0.0.0", "::"} else self.host
        log.info(
            "News Pulse system started",
            api=f"http://{display_host}:{self.port}",
            dashboard=f"http://{display_host}:{self.port}/dashboard",
            ingest_interval_seconds=self.ingest_interval_seconds,
            digest_interval_seconds=self.digest_interval_seconds,
        )

        stop_event = asyncio.Event()

        def _signal_handler():
            log.info("Shutdown signal received")
            stop_event.set()

        loop = asyncio.get_running_loop()
        import signal
        for sig in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(sig, _signal_handler)

        # Start the API/dashboard before recovery and ingestion work so the UI
        # stays available while event-driven background modules catch up.
        server_task = asyncio.create_task(server.serve(), name="news-pulse-api")
        _log_module_status("api", "starting", f"http://{display_host}:{self.port}")
        await asyncio.sleep(0.5)
        _log_module_status("api", "started", f"http://{display_host}:{self.port}")

        recovery_task = asyncio.create_task(
            self._run_startup_recovery(),
            name="news-pulse-recovery",
        )
        _log_module_status("startup-recovery", "started")
        ingester_task = asyncio.create_task(
            self._run_ingester_loop(publisher),
            name="news-pulse-ingester",
        )
        _log_module_status("ingest-emitter", "started", f"interval={self.ingest_interval_seconds}s")
        digest_task = asyncio.create_task(
            self._run_digest_loop(),
            name="news-pulse-digest",
        )
        _log_module_status("digest-worker", "started", f"interval={self.digest_interval_seconds}s")
        
        # Wait for either the stop event or the server task to finish
        try:
            wait_task = asyncio.create_task(stop_event.wait())
            done, pending = await asyncio.wait(
                {server_task, wait_task}, 
                return_when=asyncio.FIRST_COMPLETED
            )
        except asyncio.CancelledError:
            pass
        finally:
            log.info("System shutting down...")
            server.should_exit = True
            
            # Cancel all background tasks
            tasks_to_cancel = [recovery_task, ingester_task, digest_task, server_task, *worker_tasks]

            for t in tasks_to_cancel:
                if not t.done():
                    t.cancel()

            # Use return_exceptions=True and filter out CancelledError logs
            await asyncio.gather(*tasks_to_cancel, return_exceptions=True)
            
            publisher.stop()
            _log_module_status("event-publisher", "stopped")
            for worker in workers:
                await worker.stop()
                _log_module_status(worker.name, "stopped")
            if bus:
                await bus.stop()
                _log_module_status("event-bus", "stopped")
            log.info("System components stopped")

    async def _run_startup_recovery(self) -> None:
        """Republish persisted in-flight work without blocking API readiness."""

        # Give the first ingest pass a chance to commit before replaying older
        # work. This avoids making stale recovery events contend with fresh news.
        await asyncio.sleep(5)
        try:
            result = await asyncio.to_thread(
                publish_pending_recovery,
                self.ingest_address,
            )
        except Exception as exc:
            log.warning("Startup recovery failed", error=str(exc))
            return

        if result.enrichment.events_published:
            log.info(
                "Published pending enrichment events",
                articles_seen=result.enrichment.articles_seen,
                events_published=result.enrichment.events_published,
            )
        if result.alert_delivery.events_published:
            log.info(
                "Published pending alert delivery events",
                alerts_seen=result.alert_delivery.alerts_seen,
                events_published=result.alert_delivery.events_published,
            )

    async def _run_ingester_loop(self, publisher: RawItemPublisher) -> None:
        """Fetch sources periodically and publish raw-item events."""

        if not self.ingest_immediately:
            await asyncio.sleep(self.ingest_interval_seconds)

        while True:
            try:
                result = await run_ingest_once(publisher)
                log.info(
                    "Ingest pass completed",
                    sources_seen=result.sources_seen,
                    raw_items_created=result.raw_items_created,
                    events_published=result.events_published,
                    failures=result.failures,
                )
            except Exception as exc:
                log.warning("Ingest pass failed", error=str(exc))
            await asyncio.sleep(self.ingest_interval_seconds)

    async def _run_digest_loop(self) -> None:
        """Run due digest rules on a fixed polling interval."""

        while True:
            try:
                results = await asyncio.to_thread(
                    run_due_digests_blocking,
                    datetime.now(UTC),
                )
                for result in results:
                    log.info(
                        "Digest run completed",
                        rule_id=result.rule_id,
                        status=result.status,
                        item_count=result.item_count,
                        deliveries=len(result.delivery_ids),
                    )
            except SQLAlchemyError as exc:
                log.warning("Digest loop database error", error=str(exc))
            except Exception as exc:
                log.warning("Digest loop failed", error=str(exc))
            await asyncio.sleep(self.digest_interval_seconds)
