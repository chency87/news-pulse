# News Pulse

A production-grade OSINT news ingestion, scoring, trend detection, and alerting platform.

## Overview

News Pulse is an event-driven system that collects news from multiple sources (RSS, web, API, social media), normalizes and enriches the content, clusters related articles, calculates OSINT scores, detects trends, and generates alerts for operators.

## Features

- **Multi-source ingestion**: RSS, web scraping, APIs, Bluesky, Telegram, Mastodon, Reddit, YouTube, webhooks
- **Pre-LLM duplicate suppression**: Field grouping and deterministic duplicate marking before summarization
- **AI-powered enrichment**: LLM integration for summarization, entity extraction, classification
- **Clustering**: Groups related articles by canonical URLs and prefilter duplicate links
- **OSINT scoring**: Multi-factor quality scoring for clusters
- **Trend detection**: Velocity-based trend identification by region, topic, and source
- **Alerting**: Configurable alert rules with suppression windows
- **Scheduled digests**: Cron-based summaries for non-emergency news
- **Push policy rules**: Breaking, emergency, monitor, keyword, and audience routing decisions
- **Real-time streaming**: Server-sent events for live alerts
- **REST API**: Full management API for sources, articles, clusters, alerts, metrics
- **Operator dashboard**: FastAPI-served webpage for feed, cluster, alert, source, and trend monitoring
- **CLI**: Operator commands for source management, health checks, DLQ operations
- **Event-driven architecture**: ZeroMQ-based pub/sub for decoupled processing
- **Split worker topology**: fetch, normalize, enrichment, downstream pipeline, and delivery can run independently

## Quick Start

```bash
# Install dependencies
uv sync

# Prepare news_pulse.toml, news_pulse_rules.toml, and sources.
# Optional: import the packaged 668-source news-alert catalog disabled for review.
uv run news-pulse source-catalog-sync

# Then start the automated system: migrations, rule sync, ingester, worker,
# API/dashboard, alert delivery, and digest loop.
uv run news-pulse start

# Open the operator dashboard
# http://localhost:8000/dashboard

# Optional one-shot fetch and normalize for the dashboard Live Wire
uv run news-pulse source-fetch <source-id>

# Render docs
uv run mkdocs build --strict

# Optional diagnostics or split-component operation
uv run news-pulse runtime-smoke
uv run news-pulse run-bus
uv run news-pulse run-ingest
uv run news-pulse run-fetch-worker
uv run news-pulse run-normalize-worker
uv run news-pulse run-enrichment-worker
uv run news-pulse run-delivery-worker
uv run news-pulse run-digest-worker
uv run news-pulse run-api
```

## Configuration

Runtime defaults live in the central [`news_pulse.toml`](news_pulse.toml) file.
Use environment variables or `.env` for deployment-specific overrides and
secrets.
Profile-based delivery examples live in
[`news_pulse_rules.example.toml`](news_pulse_rules.example.toml). Copy the
finance, high-tech, or war/security blocks you need into `news_pulse_rules.toml`
and replace placeholder webhook destinations before running `news-pulse start`.

```toml
[database]
url = "sqlite:///./data/news_pulse.db"

[redis]
url = "redis://localhost:6379"

[broker]
transport = "redis"
ingest_bind = "tcp://127.0.0.1:5555"
events_bind = "tcp://127.0.0.1:5556"
tasks_bind = "tcp://127.0.0.1:5558"

[prefilter]
enabled = true
duplicate_window_hours = 24
similarity_threshold = 0.62

[llm_policy]
enabled = true
min_content_chars_for_llm = 40
high_value_fields = ["conflict_security", "politics", "economy", "health", "climate_disaster", "technology"]
low_value_fields = ["general"]
force_llm_fields = []
skip_llm_fields = []

[llm]
provider = "openai"
model = "gpt-4o-mini"
api_key = ""
base_url = "http://localhost:8081"

[llm.extra_body]
provider = "codex"
```

Set `NEWS_PULSE_CONFIG=/path/to/news_pulse.toml` to use a different TOML file.

Common environment overrides:

```bash
# Database
DATABASE_URL=sqlite:///./data/news_pulse.db

# Redis (required)
REDIS_URL=redis://localhost:6379

# ZeroMQ
BROKER_TRANSPORT=redis
ZMQ_INGEST_BIND=tcp://127.0.0.1:5555
ZMQ_EVENTS_BIND=tcp://127.0.0.1:5556
ZMQ_TASKS_BIND=tcp://127.0.0.1:5558

# LLM (optional)
LLM_PROVIDER=openai
LLM_API_KEY=your-api-key
LLM_MODEL=gpt-4o-mini
```

## Architecture

```
┌─────────────┐     ┌─────────────┐     ┌─────────────┐
│   Sources   │────▶│  Ingestion  │────▶│  Normalize  │
└─────────────┘     └─────────────┘     └─────────────┘
                                              │
                                              ▼
┌─────────────┐     ┌─────────────┐     ┌─────────────┐
│   Alerts    │◀────│   Trends    │◀────│ Enrichment  │
└─────────────┘     └─────────────┘     └─────────────┘
       │                   │
       ▼                   ▼
┌─────────────────────────────────────────────┐
│              REST API / CLI                  │
└─────────────────────────────────────────────┘
```

## Modules

| Module | Purpose |
|--------|---------|
| `connectors` | Source connectors (RSS, web, API, social) |
| `ingestion` | Source management, payload storage |
| `normalization` | Convert raw items to articles |
| `enrichment` | Add metadata, entities, summaries |
| `clustering` | Group related articles |
| `scoring` | OSINT quality scoring |
| `trends` | Velocity-based trend detection |
| `alerts` | Alert rule evaluation |
| `digest` | Scheduled non-emergency news summaries |
| `push_policy` | Side-effect-free push matching and decision contracts |
| `notifications` | WeCom, webhook, Slack, Telegram, email delivery |
| `broker` | ZeroMQ events, Redis state, robustness |
| `pipeline` | Event workers, DLQ management |
| `scheduler` | Timeline-based fetch scheduling |
| `ai` | LLM integration for summarization |
| `api` | FastAPI REST endpoints |
| `dashboard` | Static operator webpage served at `/dashboard` |
| `cli` | Operator commands |

## License

MIT
