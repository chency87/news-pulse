# Repository Layout

This repository is a Python package with a FastAPI API, event workers, a thin
static dashboard, and Markdown documentation rendered by MkDocs.

## Project Root

```text
.
├── .agents/              # Plans, rules, and reusable learnings
├── docs/                 # MkDocs-rendered documentation
├── src/news_pulse/       # Python package source
├── tests/                # Pytest suite
├── mkdocs.yml            # Documentation site configuration
├── news_pulse.toml       # Central runtime defaults
├── pyproject.toml        # Package metadata, dependencies, and tool config
├── README.md             # Project overview and quick start
└── uv.lock               # Locked Python dependencies
```

Generated artifacts such as `__pycache__/`, `.pytest_cache/`, `.mypy_cache/`,
`.ruff_cache/`, `site/`, `data/`, `dist/`, and `build/` are ignored and should
not be committed.

## Source Layout

```text
src/news_pulse/
├── ai/                   # LLM summarization and enrichment boundary
├── alerts/               # Alert rule evaluation and suppression
├── api/                  # FastAPI app, schemas, routes, and static dashboard
├── broker/               # ZeroMQ, Redis state, event messages, robustness
├── clustering/           # Article grouping and duplicate cluster joins
├── connectors/           # Source connector interfaces and implementations
├── db/                   # SQLAlchemy models, base, and session setup
├── enrichment/           # Article metadata, entities, summaries, prefilter gate
├── ingestion/            # Source registry, fetching, and payload storage
├── normalization/        # Raw item to article normalization
├── notifications/        # Notification delivery services
├── observability/        # Logging setup
├── pipeline/             # Event workers, DLQ, and pipeline transitions
├── prefilter/            # Pre-LLM field grouping and duplicate detection
├── scheduler/            # Fetch timeline and tier scheduling
├── scoring/              # OSINT quality scoring
├── trends/               # Trend and velocity snapshot detection
├── cli.py                # Typer operator commands
└── config.py             # TOML, environment, and `.env` settings
```

## Package Responsibilities

### `config`

Loads runtime settings from built-in defaults, the central `news_pulse.toml`
file, `.env`, and environment variables. Precedence is:

1. Explicit initialization values.
2. Environment variables.
3. `.env`.
4. TOML selected by `NEWS_PULSE_CONFIG`, or repo-root `news_pulse.toml`.
5. Built-in defaults.

Current TOML blocks are `[app]`, `[database]`, `[redis]`, `[broker]`,
`[ingestion]`, `[prefilter]`, `[storage]`, and `[llm]`.

### `db`

Owns SQLAlchemy base, engine/session setup, and ORM models. SQLite is the
current default; production deployments can switch `DATABASE_URL` to another
SQLAlchemy-supported database after adding the appropriate driver and
migrations.

### `broker`

Owns message contracts, topic names, ZeroMQ event fan-out, Redis-backed
coordination, validation, and robustness helpers.

### `connectors`

Owns source connector interfaces and platform implementations. Current
registered platforms include RSS, generic web pages, REST APIs, Bluesky,
Telegram, Mastodon, webhook, manual, Reddit, and YouTube.

### `ingestion`

Owns source fetching, raw payload persistence, raw item creation, source health
updates, and publication of `raw.item.created`.

### `normalization`

Converts raw payloads into canonical article records.

### `enrichment`

Adds language, region, entities, topics, summaries, severity, and pre-LLM
duplicate suppression decisions.

### `prefilter`

Groups articles by field-level evidence and detects conservative near
duplicates before expensive LLM summarization.

### `clustering`

Groups related articles and joins prefilter-marked duplicates into the
representative article's cluster.

### `scoring`

Computes explainable OSINT scores for articles and clusters.

### `trends`

Computes regional activity, source activity, topic velocity, and anomaly
snapshots.

### `alerts`

Evaluates rules against clusters and trend snapshots, creates alerts, and
handles suppression.

### `notifications`

Dispatches alerts to external channels and records delivery state.

### `pipeline`

Defines event worker transitions for raw item creation, normalization,
enrichment, clustering, scoring, trend detection, and alert generation.

### `api`

Exposes FastAPI routes for sources, articles, clusters, alerts, system metrics,
trends, SSE alert streaming, and the `/dashboard` webpage.

## Command Entrypoints

The package installs a `news-pulse` console script. Use `uv run news-pulse` in
local development so commands execute inside the locked project environment.

```bash
uv run news-pulse init-database
uv run news-pulse source-catalog-sync
uv run news-pulse source-list
uv run news-pulse source-fetch <source-id>
uv run news-pulse run-bus
uv run news-pulse run-fetch-worker
uv run news-pulse run-api
```

See [CLI Commands](cli.md) for the full command reference.
