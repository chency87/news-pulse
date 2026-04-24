# News Pulse System Design Plan

## Status

Reference architecture and requirements plan for a production-grade News Pulse system, based on local reference review of:

- `/workspaces/TrendRadar`
- `/workspaces/news-alert`

This document is intentionally forward-looking. It preserves product and
architecture decisions that may extend beyond the current MVP implementation;
for current code layout and implemented interfaces, see
[Repository Layout](../repository-layout.md) and [Current Codebase Judgment](../current-codebase-judgment.md).

## Reference Repo Findings

### TrendRadar

TrendRadar is a Python news monitoring and notification system. The most relevant patterns are:

- YAML-driven configuration for sources, scheduling, filtering, report modes, AI features, display regions, and notifications.
- A timeline scheduler that resolves the current period into concrete actions: collect, analyze, push, report mode, AI mode, and once-per-period deduplication.
- Separate source classes for hotlist/platform feeds and RSS feeds.
- Storage abstractions over local/remote persistence, with daily snapshots, latest crawl reads, new-title detection, retention cleanup, and AI filter state.
- Incremental, current, and daily report modes.
- AI filtering based on user interests, extracted tags, relevance scores, batching, prompt hashes, and cached classification state.
- AI translation and AI analysis as optional pipeline stages.
- Multi-channel notification dispatch with account validation, content splitting, and channel-specific formatting.
- MCP tooling that exposes stored news and notification capabilities to AI clients.

### news-alert / Sentinel

news-alert is a Next.js 15 TypeScript OSINT dashboard. The most relevant patterns are:

- A real-time geopolitical dashboard backed by Bluesky, RSS, Telegram, Mastodon, disaster, weather, travel, outage, and commodity APIs.
- Source taxonomy: `official`, `news-org`, `reporter`, `osint`, `aggregator`, `analyst`, `ground`, and `bot`.
- Regional model: `us`, `latam`, `middle-east`, `europe-russia`, `asia`, `africa`, `all`.
- Source confidence scores, fetch tiers, baseline posts per day, and measured/estimated posting rates.
- Region activity detection using recent counts divided by measured baselines.
- Source activity anomaly detection using recent source volume divided by expected baseline volume.
- Main-feed versus all-feed thinking: keep comprehensive ingestion while ranking and surfacing high-signal items separately.
- API route patterns with rate limiting, in-memory plus Postgres cache, stale-cache fallback, incremental fetch support, editorial injection, and activity logging.
- Source quality guidelines that rate sources by credibility, coverage need, and signal-to-noise.
- Dashboard design system optimized for dense editorial intelligence workflows.

## Product Goal

News Pulse should be a real-time OSINT and news intelligence platform. It will monitor configured sources, ingest raw observations, normalize and enrich them, score OSINT quality, detect trends and anomalies, cluster related stories, and deliver timely alerts through dashboards, APIs, and notification channels.

The system should combine TrendRadar's configurable scheduled collection and notification pipeline with Sentinel's OSINT source model, credibility scoring, regional activity baselines, and analyst dashboard workflow.

## Non-Goals For MVP

- Fully automated truth determination.
- Exhaustive coverage of every social or news platform.
- Advanced case management.
- Complex multi-tenant billing.
- Custom ML model training infrastructure.
- Deep media forensics.

## Primary Users

- OSINT analysts monitoring public information.
- Security, risk, and operations teams.
- Editors, researchers, and intelligence consumers.
- Internal systems consuming normalized alerts through APIs or webhooks.

## Requirements

### Source Management

- Manage source records with platform, source type, region, confidence, fetch tier, URL/handle, tags, credentials reference, baseline posts per day, and enabled state.
- Support source types from Sentinel: official, news organization, reporter, OSINT, aggregator, analyst, ground, and bot.
- Support source platforms: RSS, web page, API, webhook, Bluesky, Telegram, Mastodon, Reddit, YouTube, government feed, disaster feed, weather feed, travel advisory, and manual editorial input.
- Support fetch tiers:
  - T1: high-value sources fetched every cycle.
  - T2: normal sources fetched less frequently.
  - T3: supplementary sources fetched occasionally or during backfill.
- Track source health: last success, last failure, error class, latency, item count, duplicate rate, freshness, and rate-limit state.
- Track source quality review: credibility, coverage need, signal-to-noise, notes, and last audit date.

### Ingestion

- Ingest from scheduled polling and inbound webhooks.
- Persist raw payloads before downstream processing.
- Generate stable IDs and content hashes.
- Publish a queue message only after raw persistence succeeds.
- Enforce source-specific timeout, retry, concurrency, and rate-limit policies.
- Support backfill and replay.
- Support per-source cursors.
- Separate comprehensive ingestion from surfaced alert/feed ranking.

### Scheduling

- Use a TrendRadar-style timeline model to determine which actions run at a given time.
- Resolve schedule into collect, enrich, analyze, alert, push, and report modes.
- Support always-on, office-hours, morning/evening, crisis-mode, and custom schedules.
- Support once-per-period actions for summaries and push digests.
- Detect overlapping schedule periods.

### Normalization

- Transform raw payloads into canonical observations.
- Extract title, body/content, source, URL, canonical URL, published time, fetched time, author, language, media, reply/repost context, and external ID.
- Preserve extraction warnings.
- Do not silently infer missing data that affects confidence.

### Enrichment

- Detect language.
- Classify region using source defaults and content-based detection.
- Extract entities: people, organizations, places, countries, weapon systems, vulnerabilities, malware, commodities, infrastructure, and named events.
- Classify topics and crisis domains.
- Estimate severity.
- Generate summaries.
- Create embeddings for near-duplicate detection, search, and clustering.
- Support optional AI summarization and AI interest matching with deterministic fallback.

### OSINT Quality

- Score source reliability, content quality, corroboration, freshness, and risk.
- Keep the score explainable.
- Store score reasons with every article, observation, cluster, and alert.
- Separate quality/confidence from truth.
- Support analyst overrides and feedback.

### Deduplication And Clustering

- Exact duplicate detection by content hash and external ID.
- URL duplicate detection by canonical URL.
- Near-duplicate detection by text similarity or embeddings.
- Cluster related observations into evolving stories.
- Track cluster first seen, latest seen, source count, source diversity, regions, entities, topics, velocity, severity, confidence, and representative summary.
- Support cluster merge/split audit history.

### Trend And Anomaly Detection

- Compute regional activity using recent volume versus measured baselines, following Sentinel's region activity pattern.
- Compute per-source activity using recent posts versus source baseline posts per day.
- Compute topic/entity velocity over sliding windows.
- Suppress regions or source groups with insufficient coverage until baselines are reliable.
- Emit trend update events for dashboard and alert evaluation.

### Alerting

- Evaluate rules primarily against clusters and trend updates, not every raw item.
- Match on topics, entities, regions, keywords, source types, source tiers, severity, confidence, OSINT score, source diversity, source count, velocity, and anomaly level.
- Support suppression windows to avoid repeat alerts.
- Support alert statuses: new, reviewing, relevant, irrelevant, escalated, resolved.
- Deliver alerts through dashboard, API, webhook, email, Slack, Telegram, ntfy, and other channels as needed.

### Dashboard And API

- Provide a live alert feed, story cluster view, source health view, trend radar, article search, rule management, and review queue.
- Support incremental updates through server-sent events or WebSocket.
- Preserve Sentinel's dense editorial dashboard principles: fast scanning, visible provenance, clear severity, and confidence explanations.
- Provide stale-cache fallback for read APIs when upstream fetches fail.

## Architecture

```text
External Sources
  -> Source Connectors
  -> Raw Payload Store
  -> raw.item.created
  -> Normalization Workers
  -> article.normalized
  -> Enrichment Workers
  -> article.enriched
  -> Deduplication Workers
  -> article.deduplicated
  -> Clustering Workers
  -> cluster.updated
  -> OSINT Scoring Workers
  -> score.updated
  -> Trend Detection Workers
  -> trend.updated
  -> Alert Rule Engine
  -> alert.created
  -> Delivery Workers
  -> Dashboard / API / Notification Channels
```

## Initial Recommended Repository Layout

The current repository uses a simpler Python package layout documented in
[Repository Layout](../repository-layout.md). The layout below is retained as a
future split-out option if the API, worker runtime, and dashboard need separate
deployable applications.

```text
apps/
  api/                 # HTTP API and realtime endpoints
  dashboard/           # Analyst UI
  worker/              # Worker entrypoints

packages/
  schemas/             # Shared Pydantic/message schemas
  broker/              # ZeroMQ and Redis coordination
  connectors/          # Source connector SDK and implementations
  scheduler/           # Timeline and tier scheduling
  ingestion/           # Raw persistence and source fetch orchestration
  normalization/       # Raw-to-canonical transforms
  enrichment/          # NLP, region, entity, summary, embeddings
  scoring/             # OSINT quality scoring
  clustering/          # Deduplication and story clustering
  trends/              # Baselines, velocity, anomalies
  alerts/              # Rule engine and suppression
  notifications/       # Channel dispatch
  db/                  # Database client and migrations
  observability/       # Logs, metrics, tracing

infra/
  docker-compose.yml
  migrations/
  dashboards/

docs/
  system-design-plan.md
```

## Message Broker

Use a durable broker as the backbone of the platform.

Chosen MVP direction: ZeroMQ for low-latency realtime message fan-out plus Redis for idempotency, short-lived locks, worker coordination, and operational state.

Important production note: ZeroMQ does not provide durable queues by itself. The system must persist raw payloads, canonical records, `PipelineEvent` state, idempotency keys, and replay cursors in SQLite/Postgres/Redis before publishing downstream events. If the platform later requires broker-native durable replay at high volume, evaluate Redpanda/Kafka as a future migration.

All messages should use a versioned envelope:

```ts
type MessageEnvelope<T> = {
  id: string;
  type: string;
  version: number;
  timestamp: string;
  traceId: string;
  producer: string;
  payload: T;
};
```

Core subjects/topics:

```text
source.fetch.requested
source.fetch.completed
source.fetch.failed
raw.item.created
article.normalized
article.enriched
article.duplicate_detected
article.deduplicated
cluster.created
cluster.updated
score.updated
trend.updated
alert.created
alert.delivered
pipeline.error
```

Processing guarantees:

- At-least-once delivery.
- Idempotent consumers.
- Acknowledge only after durable side effects complete.
- Retry with exponential backoff.
- Move poison messages to dead-letter streams.
- Include stable idempotency keys in every stage.
- Support replay from raw payload storage.

## Storage

### PostgreSQL

Future production target for canonical relational state:

- Sources and source audits.
- Source health and fetch cursors.
- Raw item metadata.
- Normalized articles/observations.
- Entities and article-entity links.
- Clusters.
- Trend snapshots.
- Alert rules.
- Alerts and review state.
- Notification deliveries.
- Audit logs.

### Object Storage

Use for:

- Raw payloads.
- Scraped HTML.
- Original webhook bodies.
- Large source artifacts.
- Cached media when allowed.

### Search

Use OpenSearch or Elasticsearch for:

- Full-text article search.
- Alert search.
- Entity search.
- Cluster search.

### Vector Search

Use pgvector for MVP unless scale requires a dedicated vector store. Use it for:

- Near-duplicate detection.
- Semantic clustering.
- Related story retrieval.

### Redis

Use only for:

- Short-lived locks.
- Rate-limit counters.
- Hot cache.
- Temporary idempotency assists.

Do not use Redis as the only durable store for business state.

### SQLite

Use SQLite for the current local implementation:

- SQLAlchemy models should remain portable to Postgres.
- Avoid SQLite-specific schema features in application models.
- Introduce Alembic migrations before production schema changes become frequent.

## Canonical Schemas

### Source

```ts
type Source = {
  id: string;
  name: string;
  platform: "rss" | "web" | "api" | "webhook" | "bluesky" | "telegram" | "mastodon" | "reddit" | "youtube" | "manual";
  sourceType: "official" | "news-org" | "reporter" | "osint" | "aggregator" | "analyst" | "ground" | "bot";
  confidence: number;
  fetchTier: "T1" | "T2" | "T3";
  region: "us" | "latam" | "middle-east" | "europe-russia" | "asia" | "africa" | "all";
  url?: string;
  handle?: string;
  feedUrl?: string;
  secretRef?: string;
  enabled: boolean;
  baselinePostsPerDay?: number;
  tags: string[];
  createdAt: string;
  updatedAt: string;
};
```

### Raw Item

```ts
type RawItem = {
  id: string;
  sourceId: string;
  externalId?: string;
  url?: string;
  contentHash: string;
  fetchedAt: string;
  payloadStorageUri: string;
  payloadContentType?: string;
  traceId: string;
};
```

### Normalized Article

```ts
type NormalizedArticle = {
  id: string;
  rawItemId: string;
  sourceId: string;
  title: string;
  content: string;
  summary?: string;
  url?: string;
  canonicalUrl?: string;
  publishedAt?: string;
  fetchedAt: string;
  language?: string;
  region: string;
  sourceRegion?: string;
  authors: string[];
  mediaUrls: string[];
  verificationStatus: "unverified" | "multiple-sources" | "confirmed";
  extractionWarnings: string[];
};
```

### OSINT Score

```ts
type OSINTScore = {
  targetType: "article" | "cluster" | "source";
  targetId: string;
  sourceReliability: number;
  contentQuality: number;
  corroboration: number;
  freshness: number;
  riskPenalty: number;
  finalScore: number;
  confidence: number;
  reasons: string[];
  scoredAt: string;
};
```

### Alert

```ts
type Alert = {
  id: string;
  clusterId?: string;
  articleIds: string[];
  title: string;
  summary: string;
  severity: "low" | "medium" | "high" | "critical";
  confidence: number;
  osintQualityScore: number;
  reasons: string[];
  matchedRuleIds: string[];
  status: "new" | "reviewing" | "relevant" | "irrelevant" | "escalated" | "resolved";
  createdAt: string;
};
```

## OSINT Quality Model

Use deterministic scoring first. AI can assist with summaries and labels, but the quality score should remain explainable.

Dimensions:

- Source reliability: source type, historical accuracy, confidence score, official status, known bias, prior false-positive rate.
- Content quality: timestamp clarity, author attribution, direct evidence, primary links, entity specificity, location specificity, extraction confidence.
- Corroboration: independent source count, source diversity, matching entities/locations, time proximity, contradiction signals.
- Freshness: publication age, first-seen age, cluster update recency.
- Risk: unknown source, missing provenance, state-sponsored flag, low extraction confidence, high copy-paste propagation, sensational language.

Initial formula:

```text
finalScore =
  0.25 * sourceReliability +
  0.25 * contentQuality +
  0.30 * corroboration +
  0.15 * freshness -
  0.05 * riskPenalty
```

Weights must be configurable and versioned.

## Alert Rule Model

```ts
type AlertRule = {
  id: string;
  name: string;
  enabled: boolean;
  conditions: {
    topics?: string[];
    entities?: string[];
    regions?: string[];
    keywords?: string[];
    sourceTypes?: string[];
    fetchTiers?: string[];
    minSeverity?: number;
    minConfidence?: number;
    minOSINTQuality?: number;
    minSourceCount?: number;
    minSourceDiversity?: number;
    minVelocity?: number;
    requireAnomaly?: boolean;
  };
  suppressionWindowMinutes: number;
  deliveryChannels: string[];
  createdAt: string;
  updatedAt: string;
};
```

## API Surface

Source APIs:

```text
GET    /sources
POST   /sources
GET    /sources/:id
PATCH  /sources/:id
POST   /sources/:id/test
POST   /sources/:id/backfill
GET    /sources/:id/health
```

Feed and intelligence APIs:

```text
GET    /articles
GET    /articles/:id
GET    /clusters
GET    /clusters/:id
GET    /trends
GET    /alerts
GET    /alerts/:id
PATCH  /alerts/:id/status
POST   /alerts/:id/notes
GET    /search
```

Operations APIs:

```text
GET    /health
GET    /pipeline/health
GET    /pipeline/dead-letter
POST   /pipeline/dead-letter/:id/replay
```

Realtime APIs:

```text
GET    /stream/alerts
GET    /stream/feed
GET    /stream/trends
```

## MVP Milestones

### Milestone 1: Foundation

- Scaffold repo structure.
- Add shared schemas.
- Add PostgreSQL migrations.
- Add broker abstraction.
- Add structured logging and trace IDs.
- Add local Docker Compose for Redis and optional object storage.
- Use SQLite as the default database through SQLAlchemy.

### Milestone 2: Ingestion Vertical Slice

- Implement source registry.
- Implement RSS connector.
- Implement source scheduler with fetch tiers.
- Persist raw items.
- Publish `raw.item.created`.
- Track source health.

### Milestone 3: Normalization And Feed API

- Implement normalization worker.
- Persist normalized articles.
- Add exact deduplication.
- Add article list/detail API.
- Add basic dashboard feed.

### Milestone 4: OSINT Quality And Activity

- Add region classification.
- Add source activity baselines.
- Add region activity baselines.
- Add deterministic OSINT score v1.
- Expose score breakdown and reasons.

### Milestone 5: Clustering And Trends

- Add semantic near-duplicate detection.
- Add story clustering.
- Add trend snapshots.
- Add cluster and trend APIs.

### Milestone 6: Alerts And Notifications

- Add rule engine.
- Add suppression windows.
- Persist alerts.
- Publish `alert.created`.
- Add live alert stream.
- Add webhook and Slack/Telegram/email delivery adapters.

### Milestone 7: Production Hardening

- Add dead-letter queues.
- Add replay tooling.
- Add backfill tooling.
- Add SSRF protections.
- Add auth and role-based access.
- Add operational dashboards.
- Add integration, contract, e2e, and load tests.

## Testing Strategy

- Unit tests for connectors, normalization, scoring, region detection, activity detection, rule matching, and dedupe keys.
- Integration tests for raw item to normalized article, normalized article to scored article, article to cluster, cluster to alert, and dead-letter handling.
- Contract tests for message envelopes and API response schemas.
- End-to-end tests for source creation, ingestion, alert generation, and analyst review.
- Load tests for source bursts, queue lag, enrichment latency, search indexing, and alert fan-out.

## Security Requirements

- Store source credentials in a secrets manager or encrypted secret table.
- Protect arbitrary URL fetching against SSRF.
- Apply outbound allow/block lists where needed.
- Rate-limit public APIs.
- Audit source changes, rule changes, analyst review actions, and replay actions.
- Restrict raw payload access by role.
- Treat scraped/social data as compliance-sensitive.

## Observability Requirements

- Include trace IDs in every message, log, and API response where useful.
- Emit metrics for source fetch latency, source errors, item counts, duplicate rate, queue lag, worker latency, alert count, alert delivery failures, and false-positive feedback.
- Provide dashboards for source health, pipeline health, alert volume, trend volume, and dead-letter queues.
- Page operators on sustained source failures, broker lag, worker crash loops, and failed alert delivery.

## Initial SLO Targets

- Source fetch success rate: 99% for healthy configured sources.
- Raw item persistence latency: p95 under 5 seconds after fetch completion.
- Normalization latency: p95 under 30 seconds after raw item creation.
- Enrichment latency: p95 under 2 minutes for non-AI enrichment.
- Alert generation latency: p95 under 90 seconds after a qualifying cluster update.
- Dashboard live alert delivery: p95 under 3 seconds after alert creation.
- Queue acknowledged message loss: zero known loss.
- Replay success: 100% of retained raw items can be reprocessed without creating duplicate canonical records.
- Source health freshness: source health state updates within one fetch cycle.
- Dead-letter visibility: failed messages visible in operations UI within 60 seconds.

## Release Gates

The MVP should not be considered production-ready until all gates pass:

- Every queue consumer has an idempotency strategy and a dead-letter path.
- Raw payload persistence is tested before downstream publication.
- Source credential handling avoids plaintext secrets in source config.
- SSRF protections exist for web/API/RSS connectors.
- At least one full replay test has run from raw payload to alert.
- Baseline anomaly scoring is disabled or marked low-confidence for sources/regions without enough history.
- Alert suppression is tested against duplicate and near-duplicate cluster updates.
- Operator dashboards cover queue lag, source failures, worker errors, and alert delivery failures.
- Analyst review actions are audit logged.
- Retention settings are documented for raw payloads, normalized content, alerts, and logs.

## Production Readiness Review

### Strengths

- Uses a durable event backbone instead of tightly coupled request chains.
- Preserves raw payloads for replay and audit.
- Combines TrendRadar's scheduling/reporting discipline with Sentinel's OSINT source quality model.
- Makes source health, confidence, and activity baselines first-class.
- Separates comprehensive ingestion from high-signal alert/feed surfacing.
- Requires idempotent consumers and dead-letter handling from the start.
- Keeps OSINT quality explainable.

### Risks

- Connector maintenance will be ongoing because external feeds and social platforms change.
- Baseline-based anomaly detection can create false positives before enough historical data exists.
- AI enrichment can introduce cost, latency, and provider outage risk.
- Clustering quality depends on thresholds and evaluation samples.
- Scraping/social ingestion may carry legal, policy, and retention obligations.
- Running search, vector search, queue, object storage, and relational storage increases operational load.

### Mitigations

- Keep connectors isolated behind a stable interface.
- Require source audits and quality metadata before enabling production sources.
- Gate anomaly scoring on minimum baseline confidence and minimum volume.
- Use deterministic scoring as the production fallback when AI is unavailable.
- Start with pgvector instead of a separate vector database.
- Add replay/backfill before scaling source count.
- Capture analyst feedback and false-positive data early.
- Document source terms, rate limits, and retention rules per connector.

### Production Readiness Judgment

The architecture is robust enough for the current FastAPI, Typer, SQLite,
Redis, and ZeroMQ MVP. It covers the major production concerns: durable
ingestion, replay, idempotent processing, source health, OSINT quality
explainability, event-driven processing, alert suppression, observability, and
operational recovery.

The design should not be considered final until these decisions are closed:

- Authentication and role model for the API and dashboard.
- Durable broker migration criteria if ZeroMQ plus persisted pipeline state becomes insufficient.
- MVP source list and source compliance review.
- First alert use cases and severity thresholds.
- Initial baseline measurement period.
- Retention policy for raw payloads and normalized content.

## Recommended Initial Decision

Use Python for the API, workers, schemas, broker contracts, and pipeline services. Start with `uv`, SQLAlchemy, SQLite, Redis, and ZeroMQ. Keep SQLAlchemy models Postgres-portable so production can move to Postgres by changing `DATABASE_URL` and introducing Alembic migrations.
