# CLI Commands

The CLI provides operator commands for managing News Pulse. Examples below use
`uv run news-pulse`, which executes the installed Typer console script inside
the project environment.

## Normal Workflow

```bash
# Prepare news_pulse.toml, news_pulse_rules.toml, and sources.
# Then run the full automated system.
uv run news-pulse start

# Use a custom rule file if needed.
uv run news-pulse start --rules-path /path/to/news_pulse_rules.toml
```

`start` runs migrations when `alembic.ini` is available, validates and syncs
the rule file, then starts ingestion, pipeline processing, API/dashboard,
notification delivery, and digest scheduling. This is the command normal users
should run after preparing sources and delivery rules.

If no sources are enabled, `start` seeds and enables the small starter RSS set
so the ingester has something to fetch. The packaged source catalog remains
disabled by default until selected sources are enabled.

The remaining commands are operator tools for setup, debugging, and production
process separation.

## Initialization And Diagnostics

```bash
# Manual database/bootstrap helpers, mostly for debugging
uv run news-pulse init-database
uv run alembic upgrade head
uv run news-pulse source-catalog-sync

# Validate without starting the system
uv run news-pulse runtime-smoke
```

## Source Management

```bash
# List sources
uv run news-pulse source-list
uv run news-pulse source-list --platform rss
uv run news-pulse source-list --enabled

# Sync the packaged 668-source news-alert catalog disabled for review
uv run news-pulse source-catalog-sync
uv run news-pulse source-catalog-sync --enabled  # enable all; not recommended on SQLite

# Add source
uv run news-pulse source-add \
  --name "BBC World" \
  --platform rss \
  --source-type news-org \
  --feed-url "http://feeds.bbci.co.uk/news/world/rss.xml"

# Enable/disable
uv run news-pulse source-enable <source_id>
uv run news-pulse source-disable <source_id>

# Health check
uv run news-pulse source-health <source_id>

# Test fetch
uv run news-pulse source-test <source_id>

# Fetch immediately
uv run news-pulse source-fetch <source_id>
uv run news-pulse source-fetch <source_id> --no-process  # raw items only

# Delete
uv run news-pulse source-delete <source_id>
uv run news-pulse source-delete <source_id> --hard  # permanent
```

## System Operations

```bash
# Health check
uv run news-pulse health
uv run news-pulse runtime-smoke
```

## Fetch Operations

```bash
# Fetch one source immediately and normalize newly fetched raw items
uv run news-pulse source-fetch <source-id>
```

By default, `source-fetch` normalizes newly fetched raw items into articles
immediately. The full automated `start` command uses the Redis task queue and
split workers.

## Dead Letter Queue

```bash
# List DLQ messages
uv run news-pulse dlq-list
uv run news-pulse dlq-list --limit 10
uv run news-pulse dlq-list --message-type article.normalized

# Replay
uv run news-pulse dlq-replay --event-id <id>
uv run news-pulse dlq-replay --all

# Delete
uv run news-pulse dlq-delete --event-id <id>
uv run news-pulse dlq-delete --all
```

## Workers

```bash
# Start all local runtime components with migrations and rule sync
uv run news-pulse start
uv run news-pulse start --ingest-interval-seconds 120
uv run news-pulse start --digest-interval-seconds 30

# Start event bus for broadcast events
uv run news-pulse run-bus \
  --ingest-address tcp://127.0.0.1:5555 \
  --address tcp://127.0.0.1:5556

# Start split workers
uv run news-pulse run-fetch-worker
uv run news-pulse run-normalize-worker
uv run news-pulse run-enrichment-worker
uv run news-pulse run-delivery-worker
```

`start` runs migrations, syncs rules, starts the event bus, split workers,
periodic source ingester, digest scheduler, and FastAPI API/dashboard in one
process. Use the split commands when deploying components separately or
debugging a specific runtime boundary.

## Alert And Digest Rules

```bash
# Sync alert, digest, audience, and push policy rules from TOML
uv run news-pulse rules-validate --path news_pulse_rules.toml
uv run news-pulse alert-rules-sync --path news_pulse_rules.toml

# List immediate alert rules
uv run news-pulse alert-rules-list

# List scheduled digest rules
uv run news-pulse digest-rules-list

# List push policy rules
uv run news-pulse push-rules-list

# Dry-run push policy rules for a recent article, cluster, or trend
uv run news-pulse rules-explain article <article-id>
uv run news-pulse rules-explain cluster <cluster-id>

# Optionally record the dry-run decisions in the push decision ledger
uv run news-pulse rules-explain article <article-id> --persist

# Run one digest immediately
uv run news-pulse digest-run wecom-daily-news
```

## API Server

```bash
# Start API
uv run news-pulse run-api
uv run news-pulse run-api --host 0.0.0.0 --port 8000
uv run news-pulse run-api --reload  # development
```

The API also serves the operator dashboard at:

```text
http://localhost:8000/dashboard
```

## Documentation Site

```bash
# Render the documentation locally
uv run mkdocs build --strict

# Serve the documentation while editing
uv run mkdocs serve
```
