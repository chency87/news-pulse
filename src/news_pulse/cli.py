"""Command-line entrypoints for operators and workers."""

import asyncio

import typer
from rich.console import Console
from rich.table import Table
from sqlalchemy import select
from sqlalchemy.orm import Session

from news_pulse.config import get_settings
from news_pulse.connectors import list_connectors
from news_pulse.broker.topics import Topics
from news_pulse.db.base import utcnow
from news_pulse.db.models import Article, RawItem, Source
from news_pulse.db.session import get_session
from news_pulse.ingestion.service import IngestionService
from news_pulse.ingestion.source_catalog import sync_source_catalog
from news_pulse.ingestion.source_registry import SourceRegistry
from news_pulse.normalization.service import NormalizationService
from news_pulse.observability.logging import configure_logging, get_logger

app = typer.Typer(help="News Pulse operator and worker commands.")
console = Console()


WORKER_TOPIC_GROUPS: dict[str, list[str]] = {
    "fetch": [Topics.SOURCE_FETCH_REQUESTED],
    "normalize": [Topics.RAW_ITEM_CREATED],
    "enrich": [Topics.ARTICLE_NORMALIZED],
    "pipeline": [
        Topics.ARTICLE_ENRICHED,
        Topics.CLUSTER_UPDATED,
        Topics.SCORE_UPDATED,
        Topics.TREND_UPDATED,
    ],
    "delivery": [Topics.ALERT_DELIVERY_REQUESTED],
    "all": [
        Topics.SOURCE_FETCH_REQUESTED,
        Topics.RAW_ITEM_CREATED,
        Topics.ARTICLE_NORMALIZED,
        Topics.ARTICLE_ENRICHED,
        Topics.CLUSTER_UPDATED,
        Topics.SCORE_UPDATED,
        Topics.TREND_UPDATED,
        Topics.ALERT_DELIVERY_REQUESTED,
    ],
}


def _format_delivery_channel(channel_spec: object) -> str:
    """Render typed delivery channel specs for CLI output."""

    if isinstance(channel_spec, dict):
        channel_type = channel_spec.get("type", "unknown")
        destination = channel_spec.get("destination", "")
        return f"{channel_type}:{destination}"
    return str(channel_spec)


def _print_health_report(report: object) -> None:
    """Render a DeepHealthReport-like object."""

    from news_pulse.runtime.health import DeepHealthReport

    if not isinstance(report, DeepHealthReport):
        return
    table = Table(title=f"Runtime Health: {report.status}")
    table.add_column("Component")
    table.add_column("Status")
    table.add_column("Detail")
    for name, component in report.components.items():
        table.add_row(name, component.status, component.detail)
    console.print(table)


DEFAULT_SOURCES = [
    {
        "name": "BBC World",
        "platform": "rss",
        "source_type": "news-org",
        "feed_url": "https://feeds.bbci.co.uk/news/world/rss.xml",
        "region": "all",
        "confidence": 85,
    },
    {
        "name": "Al Jazeera",
        "platform": "rss",
        "source_type": "news-org",
        "feed_url": "https://www.aljazeera.com/xml/rss/all.xml",
        "region": "all",
        "confidence": 75,
    },
    {
        "name": "Hacker News",
        "platform": "rss",
        "source_type": "news-org",
        "feed_url": "https://hnrss.org/frontpage",
        "region": "all",
        "confidence": 70,
    },
]

DEPRECATED_DEFAULT_SOURCE_NAMES = {
    "AP News",
    "Reuters Top Stories",
}


def _sync_default_sources(session: Session) -> tuple[int, int]:
    """Create or refresh the small starter source set."""

    registry = SourceRegistry(session)
    added = 0
    updated = 0

    for spec in DEFAULT_SOURCES:
        existing = [
            source
            for source in registry.list(platform=spec["platform"])
            if source.name == spec["name"]
        ]
        if existing:
            source = existing[0]
            changed = False
            for field, value in spec.items():
                if getattr(source, field) != value:
                    setattr(source, field, value)
                    changed = True
            if not source.enabled:
                source.enabled = True
                changed = True
            if changed:
                updated += 1
            continue

        registry.create(**spec)
        added += 1

    for source in registry.list(platform="rss", enabled=True):
        if source.name in DEPRECATED_DEFAULT_SOURCE_NAMES:
            registry.disable(source.id)
            updated += 1

    session.commit()
    return added, updated


def _normalize_raw_items(session: Session, raw_items: list[RawItem]) -> list[str]:
    """Normalize fetched raw items so local CLI fetches populate the dashboard."""

    if not raw_items:
        return []

    normalized_ids: list[str] = []
    service = NormalizationService(session)
    for raw_item in raw_items:
        article_id = service.normalize_raw_item(raw_item.id)
        if article_id:
            normalized_ids.append(article_id)
    return normalized_ids


def _unprocessed_raw_items(session: Session, source_id: str | None = None) -> list[RawItem]:
    """Return raw items that do not yet have an article."""

    stmt = select(RawItem).outerjoin(Article, Article.raw_item_id == RawItem.id).where(
        Article.id.is_(None)
    )
    if source_id is not None:
        stmt = stmt.where(RawItem.source_id == source_id)
    return list(session.execute(stmt).scalars().all())


@app.command(hidden=True)
def init_database() -> None:
    """Create database tables."""
    from news_pulse.db.session import init_db

    init_db()
    try:
        from news_pulse.broker.redis_state import clear_pipeline_state

        cleared = clear_pipeline_state()
    except Exception:
        cleared = 0
    typer.echo("Database tables created.")
    if cleared:
        typer.echo(f"Cleared {cleared} queued Redis pipeline keys.")


@app.command("source-list")
def list_sources(
    platform: str | None = None,
    tier: str | None = None,
    enabled: bool = False,
) -> None:
    """List configured sources."""
    with get_session() as session:
        registry = SourceRegistry(session)
        enabled_filter = enabled if enabled else None
        sources = registry.list(platform=platform, fetch_tier=tier, enabled=enabled_filter)

        table = Table(title="Sources")
        table.add_column("Name")
        table.add_column("Platform")
        table.add_column("Type")
        table.add_column("Tier")
        table.add_column("Region")
        table.add_column("Enabled")
        table.add_column("Health")

        for source in sources:
            health = "healthy" if registry.is_healthy(source.id) else "unhealthy"
            table.add_row(
                source.name,
                source.platform,
                source.source_type,
                source.fetch_tier,
                source.region,
                "yes" if source.enabled else "no",
                health,
            )
        console.print(table)


@app.command()
def source_add(
    name: str,
    platform: str,
    source_type: str,
    url: str | None = None,
    feed_url: str | None = None,
    handle: str | None = None,
    region: str = "all",
    confidence: int = 50,
    tier: str = "T2",
) -> None:
    """Add a new source."""
    with get_session() as session:
        registry = SourceRegistry(session)
        source = registry.create(
            name=name,
            platform=platform,
            source_type=source_type,
            url=url,
            feed_url=feed_url,
            handle=handle,
            region=region,
            confidence=confidence,
            fetch_tier=tier,
        )
        typer.echo(f"Created source: {source.id}")
        typer.echo(f"  Name: {source.name}")
        typer.echo(f"  Platform: {source.platform}")


@app.command()
def source_enable(source_id: str) -> None:
    """Enable a source."""
    with get_session() as session:
        registry = SourceRegistry(session)
        registry.enable(source_id)
        typer.echo(f"Enabled source: {source_id}")


@app.command()
def source_disable(source_id: str) -> None:
    """Disable a source."""
    with get_session() as session:
        registry = SourceRegistry(session)
        registry.disable(source_id)
        typer.echo(f"Disabled source: {source_id}")


@app.command()
def source_health(source_id: str) -> None:
    """Show health status for a source."""
    with get_session() as session:
        registry = SourceRegistry(session)
        health = registry.get_health(source_id)

        if not health:
            typer.echo(f"No health data for source: {source_id}")
            return

        source = session.get(Source, source_id)
        typer.echo(f"Source: {source.name if source else source_id}")
        typer.echo(f"Last success: {health.last_success_at}")
        typer.echo(f"Last failure: {health.last_failure_at}")
        typer.echo(f"Last error: {health.last_error_message}")
        typer.echo(f"Last latency: {health.last_latency_ms}ms")
        typer.echo(f"Items fetched: {health.last_item_count}")


@app.command()
def source_test(source_id: str) -> None:
    """Test fetching a source."""

    async def _test():
        with get_session() as session:
            service = IngestionService.create(session)
            success, message = await service.test_source(source_id)
            if success:
                typer.echo(f"✓ {message}")
            else:
                typer.echo(f"✗ {message}", err=True)

    asyncio.run(_test())


@app.command()
def source_fetch(source_id: str, process: bool = True) -> None:
    """Fetch a source immediately."""

    async def _fetch():
        with get_session() as session:
            service = IngestionService.create(session)
            items = await service.fetch_source(source_id, trace_id=f"cli:{utcnow().isoformat()}")
            raw_items = _unprocessed_raw_items(session, source_id) if process else items
            article_ids = _normalize_raw_items(session, raw_items) if process else []
            typer.echo(f"Fetched {len(items)} raw items, created {len(article_ids)} articles")

    asyncio.run(_fetch())


@app.command()
def source_delete(source_id: str, hard: bool = False) -> None:
    """Delete a source."""
    with get_session() as session:
        registry = SourceRegistry(session)
        registry.delete(source_id, hard=hard)
        action = "deleted" if hard else "disabled"
        typer.echo(f"Source {source_id} {action}")


@app.command("connectors", hidden=True)
def connector_list() -> None:
    """List available connectors."""
    platforms = list_connectors()
    table = Table(title="Available Connectors")
    table.add_column("Platform")
    for platform in platforms:
        table.add_row(platform)
    console.print(table)


@app.command("status", hidden=True)
def show_status() -> None:
    """Show system status."""
    settings = get_settings()

    table = Table(title="System Status")
    table.add_column("Setting")
    table.add_column("Value")
    table.add_row("Environment", settings.environment)
    table.add_row("Storage Mode", settings.storage_mode)
    table.add_row("Fetch Timeout", f"{settings.source_fetch_timeout_seconds}s")

    with get_session() as session:
        registry = SourceRegistry(session)
        enabled = registry.list(enabled=True)
        table.add_row("Enabled Sources", str(len(enabled)))

    console.print(table)


@app.command("source-catalog-sync")
def source_catalog_sync(
    path: str | None = None,
    enabled: bool = False,
) -> None:
    """Sync the packaged news-alert source catalog into the database.

    Catalog sources are imported disabled by default so a local SQLite runtime
    does not immediately fetch hundreds of sources at startup.
    """
    from news_pulse.runtime.bootstrap import run_migrations

    run_migrations()
    with get_session() as session:
        result = sync_source_catalog(session, path=path, enabled=enabled)
        typer.echo(
            f"Synced {result.total} catalog sources: "
            f"{result.added} added, {result.updated} updated, {result.skipped} unchanged"
        )


@app.command("dlq-list")
def dlq_list(
    limit: int = 50,
    message_type: str | None = None,
) -> None:
    """List dead letter queue messages."""
    with get_session() as session:
        from news_pulse.pipeline.events import DeadLetterService

        service = DeadLetterService(session)
        messages = service.list_dead_letters(limit=limit, message_type=message_type)

        table = Table(title="Dead Letter Queue")
        table.add_column("ID")
        table.add_column("Message Type")
        table.add_column("Trace ID")
        table.add_column("Created At")
        table.add_column("Error")

        for msg in messages:
            table.add_row(
                msg.id[:8],
                msg.message_type,
                msg.trace_id[:16],
                str(msg.created_at)[:19],
                (msg.error or "")[:40],
            )
        console.print(table)


@app.command("dlq-replay")
def dlq_replay(
    event_id: str | None = None,
    all: bool = False,
    message_type: str | None = None,
) -> None:
    """Replay dead letter queue messages."""
    with get_session() as session:
        from news_pulse.pipeline.events import DeadLetterService

        service = DeadLetterService(session)

        if all:
            count = service.replay_all(message_type=message_type)
            typer.echo(f"Replayed {count} messages")
        elif event_id:
            service.replay(event_id)
            typer.echo(f"Replayed {event_id}")
        else:
            typer.echo("Specify --event-id or --all")


@app.command("dlq-delete")
def dlq_delete(
    event_id: str | None = None,
    all: bool = False,
) -> None:
    """Delete dead letter queue messages."""
    with get_session() as session:
        from news_pulse.pipeline.events import DeadLetterService

        service = DeadLetterService(session)

        if all:
            count = service.delete_all()
            typer.echo(f"Deleted {count} messages")
        elif event_id:
            service.delete(event_id)
            typer.echo(f"Deleted {event_id}")
        else:
            typer.echo("Specify --event-id or --all")


@app.command("alert-rules-sync")
def alert_rules_sync(
    path: str = "news_pulse_rules.toml",
) -> None:
    """Sync alert, digest, audience, and push policy rules from TOML."""
    import tomllib
    from pathlib import Path

    from news_pulse.alerts.service import AlertRuleEngine
    from news_pulse.digest.service import DigestService
    from news_pulse.push_policy.service import PushPolicyEngine

    config_path = Path(path)
    if not config_path.exists():
        typer.echo(f"Error: {path} not found.", err=True)
        raise typer.Exit(1)

    with config_path.open("rb") as f:
        data = tomllib.load(f)
    
    rules_spec = data.get("rules", [])
    digests_spec = data.get("digests", [])
    audiences_spec = data.get("audiences", [])
    push_rules_spec = data.get("push_rules", [])
    if not rules_spec and not digests_spec and not audiences_spec and not push_rules_spec:
        typer.echo("No alert, digest, audience, or push policy rules found in TOML file.")
        return

    with get_session() as session:
        engine = AlertRuleEngine(session)
        rule_added, rule_updated = engine.sync_rules(rules_spec) if rules_spec else (0, 0)
        digest_added, digest_updated = (
            DigestService(session).sync_rules(digests_spec) if digests_spec else (0, 0)
        )
        audience_added, audience_updated, push_added, push_updated = (
            PushPolicyEngine(session).sync(push_rules_spec, audiences_spec)
            if push_rules_spec or audiences_spec
            else (0, 0, 0, 0)
        )
        typer.echo(
            "Sync complete: "
            f"alerts {rule_added} added/{rule_updated} updated; "
            f"digests {digest_added} added/{digest_updated} updated; "
            f"audiences {audience_added} added/{audience_updated} updated; "
            f"push rules {push_added} added/{push_updated} updated."
        )


@app.command("rules-validate")
def rules_validate(
    path: str = "news_pulse_rules.toml",
) -> None:
    """Validate synced rule TOML without writing to the application database."""

    from news_pulse.rules.validation import validate_rules_file

    try:
        result = validate_rules_file(path)
    except Exception as exc:
        typer.echo(f"Rules invalid: {exc}", err=True)
        raise typer.Exit(1) from exc

    typer.echo(
        "Rules valid: "
        f"{result.rules} alerts, {result.digests} digests, "
        f"{result.audiences} audiences, {result.push_rules} push rules."
    )


@app.command("alert-rules-list")
def alert_rules_list() -> None:
    """List configured alert rules."""
    from news_pulse.db.models import AlertRule

    with get_session() as session:
        rules = session.execute(select(AlertRule)).scalars().all()

        table = Table(title="Alert Rules")
        table.add_column("ID")
        table.add_column("Name")
        table.add_column("Enabled")
        table.add_column("Channels")

        for rule in rules:
            table.add_row(
                rule.id,
                rule.name,
                "yes" if rule.enabled else "no",
                ", ".join(_format_delivery_channel(spec) for spec in rule.delivery_channels),
            )
        console.print(table)


@app.command("digest-rules-list")
def digest_rules_list() -> None:
    """List configured digest rules."""
    from news_pulse.db.models import DigestRule

    with get_session() as session:
        rules = session.execute(select(DigestRule)).scalars().all()

        table = Table(title="Digest Rules")
        table.add_column("ID")
        table.add_column("Name")
        table.add_column("Enabled")
        table.add_column("Schedule")
        table.add_column("Window")
        table.add_column("Channels")

        for rule in rules:
            table.add_row(
                rule.id,
                rule.name,
                "yes" if rule.enabled else "no",
                rule.schedule,
                f"{rule.window_minutes}m",
                ", ".join(_format_delivery_channel(spec) for spec in rule.delivery_channels),
            )
        console.print(table)


@app.command("digest-run")
def digest_run(
    rule_id: str,
    force: bool = False,
) -> None:
    """Run one digest rule immediately."""
    from news_pulse.digest.service import DigestService

    async def _run() -> None:
        with get_session() as session:
            result = await DigestService(session).run_rule(rule_id, force=force)
            typer.echo(
                f"Digest {result.rule_id}: {result.status}, "
                f"{result.item_count} items, {len(result.delivery_ids)} deliveries."
            )

    asyncio.run(_run())


@app.command("push-rules-list")
def push_rules_list() -> None:
    """List configured push policy rules."""
    from news_pulse.db.models import PushRule

    with get_session() as session:
        rules = session.execute(select(PushRule)).scalars().all()

        table = Table(title="Push Policy Rules")
        table.add_column("ID")
        table.add_column("Name")
        table.add_column("Enabled")
        table.add_column("Mode")
        table.add_column("Priority")
        table.add_column("Audiences")
        table.add_column("Channels")

        for rule in rules:
            table.add_row(
                rule.id,
                rule.name,
                "yes" if rule.enabled else "no",
                rule.mode,
                rule.priority,
                ", ".join(rule.audiences or []),
                ", ".join(_format_delivery_channel(spec) for spec in rule.delivery_channels),
            )
        console.print(table)


@app.command("rules-explain")
def rules_explain(
    candidate_type: str,
    candidate_id: str,
    persist: bool = False,
) -> None:
    """Dry-run push policy rules for an article, cluster, or trend."""

    from news_pulse.push_policy.candidates import build_candidate
    from news_pulse.push_policy.service import PushPolicyEngine

    with get_session() as session:
        try:
            candidate = build_candidate(session, candidate_type, candidate_id)
        except ValueError as exc:
            typer.echo(str(exc), err=True)
            raise typer.Exit(1) from exc

        engine = PushPolicyEngine(session)
        decisions = engine.evaluate(candidate)

        table = Table(title=f"Rule Explain: {candidate.candidate_type}:{candidate.candidate_id}")
        table.add_column("Rule")
        table.add_column("Action")
        table.add_column("Priority")
        table.add_column("Channels")
        table.add_column("Reason")
        for decision in decisions:
            table.add_row(
                decision.rule_id,
                decision.action,
                decision.priority,
                ", ".join(
                    f"{channel.channel_type}:{channel.destination}"
                    for channel in decision.channels
                ),
                decision.reason,
            )
        console.print(table)

        if not decisions:
            typer.echo("No push policy rules matched.")
            return

        if persist:
            record_ids = engine.record_decisions(
                decisions,
                metadata={"source": "cli.rules_explain"},
            )
            typer.echo(f"Recorded {len(record_ids)} push decisions.")


def _run_pipeline_worker(
    name: str = "pipeline",
    topics: str = (
        ",".join(WORKER_TOPIC_GROUPS["all"])
    ),
    address: str = "tcp://127.0.0.1:5558",
    log_level: str = "INFO",
) -> None:
    """Run an event-driven worker with error handling."""
    from news_pulse.broker.events import PipelineEventWorker

    configure_logging(level=log_level)
    log = get_logger("worker")

    topic_list = [t.strip() for t in topics.split(",")]

    async def _run():
        worker = PipelineEventWorker(name=name, tasks_address=address, topics=topic_list)
        await worker.start()

        for topic in topic_list:
            if topic == Topics.SOURCE_FETCH_REQUESTED:
                worker.register(topic, worker.handle_source_fetch_requested)
            elif topic == Topics.RAW_ITEM_CREATED:
                worker.register(topic, worker.handle_raw_item_created)
            elif topic == Topics.ARTICLE_NORMALIZED:
                worker.register(topic, worker.handle_article_normalized)
            elif topic == Topics.ARTICLE_ENRICHED:
                worker.register(topic, worker.handle_article_enriched)
            elif topic == Topics.CLUSTER_UPDATED:
                worker.register(topic, worker.handle_cluster_updated)
            elif topic == Topics.SCORE_UPDATED:
                worker.register(topic, worker.handle_score_updated)
            elif topic == Topics.TREND_UPDATED:
                worker.register(topic, worker.handle_trend_updated)
            elif topic == Topics.ALERT_DELIVERY_REQUESTED:
                worker.register(topic, worker.handle_alert_delivery_requested)

        log.info("Worker started", worker=name, topics=topic_list)

        try:
            await worker.run()
        except KeyboardInterrupt:
            log.info("Worker shutting down", worker=name)
        except Exception as e:
            log.error("Worker crashed", worker=name, error=str(e))
        finally:
            await worker.stop()

    asyncio.run(_run())


def _run_named_worker(
    worker_name: str,
    group_name: str,
    address: str,
    log_level: str,
) -> None:
    _run_pipeline_worker(
        name=worker_name,
        topics=",".join(WORKER_TOPIC_GROUPS[group_name]),
        address=address,
        log_level=log_level,
    )


@app.command("run-fetch-worker")
def run_fetch_worker(
    address: str = "tcp://127.0.0.1:5558",
    log_level: str = "INFO",
) -> None:
    """Run the source-fetch worker."""

    _run_named_worker("fetch", "fetch", address, log_level)


@app.command("run-normalize-worker")
def run_normalize_worker(
    address: str = "tcp://127.0.0.1:5558",
    log_level: str = "INFO",
) -> None:
    """Run the raw-item normalization worker."""

    _run_named_worker("normalize", "normalize", address, log_level)


@app.command("run-enrichment-worker")
def run_enrichment_worker(
    address: str = "tcp://127.0.0.1:5558",
    log_level: str = "INFO",
) -> None:
    """Run the batched enrichment worker."""

    _run_named_worker("enrich", "enrich", address, log_level)


@app.command("run-delivery-worker")
def run_delivery_worker(
    address: str = "tcp://127.0.0.1:5558",
    log_level: str = "INFO",
) -> None:
    """Run the external notification delivery worker."""

    _run_named_worker("delivery", "delivery", address, log_level)


@app.command("run-ingest")
def run_ingest(
    ingest_interval_seconds: int = 300,
    ingest_immediately: bool = True,
    ingest_address: str | None = None,
    log_level: str = "INFO",
) -> None:
    """Emit scheduled source fetch requests without running other modules."""

    from news_pulse.broker.events import EventPublisher
    from news_pulse.runtime.supervisor import run_ingest_once

    configure_logging(level=log_level)
    log = get_logger("ingest")

    async def _run() -> None:
        publisher = EventPublisher(connect_address=ingest_address)
        publisher.start()
        try:
            if not ingest_immediately:
                await asyncio.sleep(ingest_interval_seconds)
            while True:
                result = await run_ingest_once(publisher)
                log.info(
                    "Ingest emitter pass completed",
                    sources_seen=result.sources_seen,
                    events_published=result.events_published,
                    failures=result.failures,
                )
                await asyncio.sleep(ingest_interval_seconds)
        except KeyboardInterrupt:
            log.info("Ingest emitter shutting down")
        finally:
            publisher.stop()

    asyncio.run(_run())


@app.command("run-digest-worker")
def run_digest_worker(
    digest_interval_seconds: int = 60,
    log_level: str = "INFO",
) -> None:
    """Run scheduled digest execution without starting the full runtime."""

    from datetime import UTC, datetime

    from news_pulse.runtime.supervisor import run_due_digests_blocking

    configure_logging(level=log_level)
    log = get_logger("digest-worker")

    async def _run() -> None:
        try:
            while True:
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
                await asyncio.sleep(digest_interval_seconds)
        except KeyboardInterrupt:
            log.info("Digest worker shutting down")

    asyncio.run(_run())


@app.command("run-bus")
def run_event_bus(
    address: str = "tcp://127.0.0.1:5556",
    tasks_address: str = "tcp://127.0.0.1:5558",
    ingest_address: str = "tcp://127.0.0.1:5555",
    log_level: str = "INFO",
) -> None:
    """Run the event bus forwarder."""
    from news_pulse.broker.events import EventBus
    from news_pulse.observability.logging import configure_logging

    configure_logging(level=log_level)
    log = get_logger("bus")

    async def _run():
        bus = EventBus(
            bind_address=address, 
            publish_address=ingest_address,
            tasks_address=tasks_address
        )
        await bus.start()
        log.info(
            "Event bus started", 
            broadcasts=address, 
            ingest=ingest_address,
            tasks=tasks_address
        )
        try:
            while True:
                await asyncio.sleep(1)
        except KeyboardInterrupt:
            log.info("Event bus shutting down")
        finally:
            await bus.stop()

    asyncio.run(_run())


@app.command("start")
def start_system(
    host: str = "0.0.0.0",
    port: int = 8000,
    ingest_interval_seconds: int = 300,
    digest_interval_seconds: int = 60,
    ingest_immediately: bool = True,
    rules_path: str = "news_pulse_rules.toml",
    migrate: bool = True,
) -> None:
    """Start the full automated system after migrations and rule sync."""

    _run_system(
        host=host,
        port=port,
        ingest_interval_seconds=ingest_interval_seconds,
        digest_interval_seconds=digest_interval_seconds,
        ingest_immediately=ingest_immediately,
        rules_path=rules_path,
        sync_rules=True,
        migrate=migrate,
    )


def _run_system(
    host: str,
    port: int,
    ingest_interval_seconds: int,
    digest_interval_seconds: int,
    ingest_immediately: bool,
    rules_path: str,
    sync_rules: bool,
    migrate: bool,
    bus_address: str | None = None,
    ingest_address: str | None = None,
    tasks_address: str | None = None,
) -> None:
    from news_pulse.runtime.bootstrap import bootstrap_runtime
    from news_pulse.runtime.supervisor import SystemSupervisor

    configure_logging()
    try:
        bootstrap = bootstrap_runtime(
            rules_path=rules_path,
            sync_rules=sync_rules,
            migrate=migrate,
        )
    except Exception as exc:
        typer.echo(f"Startup bootstrap failed: {exc}", err=True)
        raise typer.Exit(1) from exc

    enabled_sources = bootstrap.enabled_sources
    total_sources = bootstrap.total_sources
    if enabled_sources == 0:
        with get_session() as session:
            added, updated = _sync_default_sources(session)
            enabled_sources = len(SourceRegistry(session).list(enabled=True))
            total_sources = len(SourceRegistry(session).list())
        typer.echo(
            "No enabled sources found; "
            f"seeded starter sources ({added} added, {updated} updated)."
        )

    typer.echo(
        "Startup ready: "
        f"{enabled_sources}/{total_sources} sources enabled; "
        f"rules_synced={bootstrap.rules_synced}; "
        f"alerts={bootstrap.alerts}; digests={bootstrap.digests}; "
        f"audiences={bootstrap.audiences}; push_rules={bootstrap.push_rules}."
    )
    if total_sources and enabled_sources < total_sources:
        typer.echo(
            "Only enabled sources are fetched. Use "
            "`uv run news-pulse source-catalog-sync --enabled` or "
            "`uv run news-pulse source-enable <source-id>` to increase coverage."
        )
    supervisor = SystemSupervisor(
        host=host,
        port=port,
        ingest_interval_seconds=ingest_interval_seconds,
        digest_interval_seconds=digest_interval_seconds,
        ingest_immediately=ingest_immediately,
        bus_address=bus_address,
        ingest_address=ingest_address,
        tasks_address=tasks_address,
    )
    asyncio.run(supervisor.run())


@app.command()
def health() -> None:
    """Show system health status."""
    from news_pulse.runtime.health import run_deep_health

    _print_health_report(run_deep_health())


@app.command("runtime-smoke")
def runtime_smoke(
    rules_path: str = "news_pulse_rules.toml",
    require_redis: bool = False,
    check_llm: bool = True,
) -> None:
    """Run a local readiness smoke check for DB, runtime health, and rules."""

    from news_pulse.rules.validation import validate_rules_file
    from news_pulse.runtime.health import run_deep_health

    report = run_deep_health(require_redis=require_redis, check_llm=check_llm)
    _print_health_report(report)
    if report.status == "unhealthy":
        raise typer.Exit(1)

    try:
        validation = validate_rules_file(rules_path)
    except Exception as exc:
        typer.echo(f"Rules invalid: {exc}", err=True)
        raise typer.Exit(1) from exc

    typer.echo(
        "Rules valid: "
        f"{validation.rules} alerts, {validation.digests} digests, "
        f"{validation.audiences} audiences, {validation.push_rules} push rules."
    )
    typer.echo("Runtime smoke check passed.")


@app.command("run-api")
def run_api(
    host: str = "0.0.0.0",
    port: int = 8000,
    reload: bool = False,
) -> None:
    """Start the REST API server."""
    import uvicorn

    from news_pulse.api.main import app

    uvicorn.run(
        app,
        host=host,
        port=port,
        reload=reload,
    )


if __name__ == "__main__":
    app()
