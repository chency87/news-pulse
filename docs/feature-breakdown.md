# Feature Breakdown

## Feature 1: Source Registry

Goal: manage source metadata, fetch tiers, confidence, quality review, and source health.

Primary files:

- `src/news_pulse/db/models.py`
- `src/news_pulse/connectors/base.py`
- future API/admin modules

Implementation tasks:

- Create source CRUD functions.
- Validate platform/source type/fetch tier values.
- Add source test endpoint or CLI command.
- Add source audit fields if source review needs more structure.
- Add seed/import command for source catalogs.

Acceptance criteria:

- A source can be created, disabled, fetched, and health-tracked.
- Source metadata supports Sentinel-style confidence, region, source type, fetch tier, and baseline posts per day.

## Feature 2: Ingestion Layer

Goal: monitor sources, fetch raw items, store raw payloads, and emit events.

Primary files:

- `src/news_pulse/ingestion/service.py`
- `src/news_pulse/ingestion/payload_store.py`
- `src/news_pulse/connectors/rss.py`
- `src/news_pulse/broker/messages.py`
- `src/news_pulse/broker/topics.py`

Implementation tasks:

- Finish `IngestionService.fetch_source`.
- Add source health success/failure updates.
- Handle duplicate raw items without crashing.
- Publish `raw.item.created` after each committed raw item.
- Add Redis source locks.
- Add source cursor support.

Acceptance criteria:

- Fetching one RSS source creates durable `RawItem` rows.
- Raw payload bytes are recoverable from `payload_storage_uri`.
- Duplicate fetches do not create duplicate canonical raw rows.

## Feature 3: Scheduler

Goal: decide when to collect, enrich, analyze, alert, and push.

Primary file:

- `src/news_pulse/scheduler/timeline.py`

Implementation tasks:

- Define schedule config schema.
- Implement `TimelineScheduler.resolve`.
- Add fetch-tier cadence policy.
- Add once-per-period execution keys.
- Detect overlapping periods.

Acceptance criteria:

- Scheduler can resolve current actions for always-on, office-hours, and crisis-mode schedules.
- Overlapping periods fail fast or follow an explicit conflict policy.

## Feature 4: Normalization

Goal: convert raw payloads into canonical articles.

Primary file:

- `src/news_pulse/normalization/service.py`

Implementation tasks:

- Implement payload loading.
- Add RSS/feedparser entry parser.
- Add canonical URL resolution.
- Add language hints.
- Upsert `Article` idempotently.
- Publish `article.normalized`.

Acceptance criteria:

- A raw RSS item becomes one canonical `Article`.
- Extraction warnings are preserved.
- Reprocessing the same raw item does not create duplicate articles.

## Feature 5: Enrichment

Goal: add intelligence metadata.

Primary file:

- `src/news_pulse/enrichment/service.py`

Implementation tasks:

- Add region classifier.
- Add entity extraction interface.
- Add topic classifier.
- Add severity estimator.
- Add summary interface.
- Add embedding interface.

Acceptance criteria:

- Enrichment can run with deterministic fallbacks.
- AI provider outages do not stop the pipeline.

## Feature 6: OSINT Quality Scoring

Goal: create explainable source/article/cluster quality scores.

Primary file:

- `src/news_pulse/scoring/service.py`

Implementation tasks:

- Implement `score_article`.
- Implement `score_cluster`.
- Store `OSINTScore` rows.
- Version score formulas.
- Include human-readable reasons.

Acceptance criteria:

- Every scored target has numeric dimensions and reasons.
- Low-confidence and low-corroboration items are explainable.

## Feature 7: Clustering

Goal: group related articles into story clusters.

Primary files:

- future `src/news_pulse/clustering/`
- `src/news_pulse/db/models.py`

Implementation tasks:

- Add exact duplicate matching.
- Add canonical URL matching.
- Add embedding similarity matching.
- Create/update clusters.
- Maintain `ClusterArticle` links.

Acceptance criteria:

- Duplicate articles are linked instead of surfaced independently.
- Related articles update source count, diversity, velocity, and latest-seen time.

## Feature 8: Trend Detection

Goal: detect regional, source, topic, and entity anomalies.

Primary file:

- `src/news_pulse/trends/service.py`

Implementation tasks:

- Implement region baseline calculations.
- Implement source activity calculations.
- Implement topic/entity velocity.
- Gate scoring when baseline confidence is insufficient.
- Store `TrendSnapshot` rows.

Acceptance criteria:

- Region and source anomalies require minimum volume and baseline confidence.
- Trend snapshots are queryable and can trigger alerts.

## Feature 9: Alerting

Goal: convert cluster/trend updates into actionable alerts.

Primary file:

- `src/news_pulse/alerts/service.py`

Implementation tasks:

- Implement rule condition matching.
- Add suppression windows.
- Create `Alert` and `AlertArticle` records.
- Publish `alert.created`.

Acceptance criteria:

- Rules can match by region, topic, entity, score, source count, source diversity, velocity, and anomaly requirement.
- Duplicate cluster updates do not spam alerts.

## Feature 10: Notifications

Goal: deliver alerts to channels.

Primary file:

- `src/news_pulse/notifications/service.py`

Implementation tasks:

- Add webhook delivery.
- Add Slack delivery.
- Add Telegram delivery.
- Add email delivery later.
- Store `NotificationDelivery` records.

Acceptance criteria:

- Delivery attempts are auditable.
- Failed deliveries retry or surface operator-visible errors.

## Feature 11: Worker Runtime

Goal: wire ZeroMQ topics to service calls.

Primary files:

- `src/news_pulse/pipeline/workers.py`
- `src/news_pulse/broker/zeromq.py`
- `src/news_pulse/broker/redis_state.py`

Implementation tasks:

- Parse message envelopes.
- Apply Redis idempotency.
- Call the correct service function.
- Persist `PipelineEvent` rows.
- Publish next-stage messages.
- Publish `pipeline.error` on failure.

Acceptance criteria:

- Each pipeline stage can be run independently.
- A failed message can be diagnosed and replayed.

