# Architecture & Data Flow

This document describes the system architecture and how data flows through News Pulse.

## High-Level Architecture

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                              News Pulse                                     │
├─────────────────────────────────────────────────────────────────────────────┤
│                                                                              │
│  ┌──────────────┐     ┌──────────────────────────────────────────────┐    │
│  │   Sources    │     │              Ingestion Pipeline                │    │
│  │  (RSS, Web,  │────▶│  ┌─────────┐  ┌──────────┐  ┌────────────┐  │    │
│  │   API, etc)  │     │  │ Fetch   │─▶│ Normalize │─▶│  Enrich    │  │    │
│  └──────────────┘     │  └─────────┘  └──────────┘  └────────────┘  │    │
│                       └──────────────────────────────────────────────┘    │
│                                        │                                    │
│                                        ▼                                    │
│                       ┌──────────────────────────────────────────────┐    │
│                       │           Processing Pipeline                  │    │
│                       │  ┌─────────┐  ┌──────────┐  ┌─────────────┐   │    │
│                       │  │ Cluster │─▶│  Score   │─▶│   Trends    │   │    │
│                       │  └─────────┘  └──────────┘  └─────────────┘   │    │
│                       └──────────────────────────────────────────────┘    │
│                                        │                                    │
│                                        ▼                                    │
│                       ┌──────────────────────────────────────────────┐    │
│                       │              Alert Pipeline                   │    │
│                       │  ┌─────────────┐  ┌───────────────────────┐  │    │
│                       │  │Rule Engine  │─▶│   Notifications       │  │    │
│                       │  └─────────────┘  │ (Slack, Telegram,    │  │    │
│                       │                   │  Email, Webhook)      │  │    │
│                       └──────────────────────────────────────────────┘    │
│                                        │                                    │
│                                        ▼                                    │
│  ┌─────────────────────────────────────────────────────────────────────┐   │
│  │                         Interfaces                                 │   │
│  │  ┌─────────────────┐  ┌─────────────────┐  ┌─────────────────┐    │   │
│  │  │  REST API       │  │      CLI        │  │    SSE Stream   │    │   │
│  │  │  (FastAPI)      │  │  (Typer)        │  │  (Real-time)    │    │   │
│  │  └─────────────────┘  └─────────────────┘  └─────────────────┘    │   │
│  └─────────────────────────────────────────────────────────────────────┘   │
│                                                                              │
│  ┌─────────────────────────────────────────────────────────────────────┐   │
│  │                    Infrastructure                                   │   │
│  │  ┌─────────────┐  ┌─────────────┐  ┌────────────────────────────┐  │   │
│  │  │  SQLite     │  │   Redis     │  │     ZeroMQ                │  │   │
│  │  │  (storage)  │  │  (state)    │  │   (events)                │  │   │
│  │  └─────────────┘  └─────────────┘  └────────────────────────────┘  │   │
│  └─────────────────────────────────────────────────────────────────────┘   │
│                                                                              │
└─────────────────────────────────────────────────────────────────────────────┘
```

## Data Flow: Source to Alert

```
┌─────────────┐     ┌─────────────┐     ┌─────────────┐     ┌─────────────┐
│  Source    │     │   Fetch     │     │  Normalize  │     │  Enrich     │
│  (RSS/     │────▶│  (Connector)│────▶│  (RawItem   │────▶│  (Article   │
│   Web/API) │     │             │     │   → Article)│     │   + meta)   │
└─────────────┘     └─────────────┘     └─────────────┘     └─────────────┘
                                                                        │
                                                                        ▼
┌─────────────┐     ┌─────────────┐     ┌─────────────┐     ┌─────────────┐
│   Alert     │◀────│   Trends    │◀────│   Score     │◀────│   Cluster   │
│  (Notified) │     │  (Velocity) │     │ (OSINT Q)   │     │(Grouping)   │
└─────────────┘     └─────────────┘     └─────────────┘     └─────────────┘
```

## Pipeline Stage Details

### Stage 1: Source → RawItem

```
Source (RSS feed)
       │
       ▼
Connector.fetch()
       │
       ▼
FetchResult(items=[ConnectorRawItem, ...])
       │
       ▼
IngestionService.fetch_source()
       │
       ├─ Deduplicate (external_id, content_hash)
       │
       ▼
RawItem persisted
       │
       ▼
Event: raw.item.created
```

### Stage 2: RawItem → Article

```
RawItem
       │
       ▼
NormalizationService.normalize_raw_item()
       │
       ▼
Article created (title, content, url, canonical_url)
       │
       ▼
Event: article.normalized
```

### Stage 3: Article → Enriched

```
Article
       │
       ▼
EnrichmentService.enrich_article()
       │
       ├─ Region classification (source or keyword)
       ├─ Entity extraction (keyword + LLM)
       ├─ Topic classification (keyword)
       ├─ Severity estimation (keyword)
       └─ Summary generation (LLM or fallback)
       │
       ▼
Event: article.enriched
```

### Stage 4: Enriched → Cluster

```
Enriched Article
       │
       ▼
ClusteringService.cluster_article()
       │
       ├─ Check canonical_url match
       │     │
       │     ├─ Found → Merge into existing
       │     │
       │     └─ Not found → Create new cluster
       │
       └─ Update cluster metadata
           (title, summary, topics, severity, confidence)
       │
       ▼
Event: cluster.updated
```

### Stage 5: Cluster → Score

```
Cluster
       │
       ▼
ScoringService.score_cluster()
       │
       ├─ Source quality (30%)
       ├─ Verification (20%)
       ├─ Diversity (20%)
       ├─ Recency (15%)
       └─ Topic relevance (15%)
       │
       ▼
OSINTScore persisted
       │
       ▼
Event: score.updated
```

### Stage 6: Score → Trend

```
Scored Cluster
       │
       ▼
TrendDetectionService.detect_for_cluster()
       │
       ├─ Extract (region, topic, source) dimensions
       ├─ Increment counters
       ├─ Compare to baseline
       │
       └─ If multiplier > threshold:
           TrendSnapshot created
       │
       ▼
Event: trend.updated
```

### Stage 7: Trend/Cluster → Alert

```
TrendSnapshot / Cluster
       │
       ▼
AlertRuleEngine.evaluate_*()
       │
       ├─ Check conditions (topics, score, scope, multiplier)
       ├─ Create Alert if matched
       └─ Apply suppression (if configured)
       │
       ▼
Alert persisted (status=new)
       │
       ▼
Event: alert.created
       │
       ▼
NotificationDispatcher.deliver_alert()
```

## Event Topics

```
Source Fetch:
  source.fetch.requested → source.fetch.completed / source.fetch.failed

Pipeline:
  raw.item.created → article.normalized → article.enriched → cluster.updated

Scoring & Trends:
  score.updated → trend.updated

Alerts:
  alert.created → alert.delivered

Errors:
  pipeline.error
```

## Component Interactions

### Scheduler → Ingestion

```
TimelineScheduler.get_active_sources_for_tier("T1")
       │
       ▼
For each source:
  IngestionService.fetch_source()
       │
       ▼
RawItems created
```

### API → Services

```
GET /sources → SourceRegistry.list()
GET /articles → select(Article)
GET /clusters → select(Cluster)
GET /alerts → select(Alert)
POST /sources → SourceRegistry.create()
```

### CLI → Services

```
source-list → SourceRegistry.list()
source-add → SourceRegistry.create()
source-health → SourceRegistry.get_health()
source-fetch → IngestionService.fetch_source()
dlq-list → DeadLetterService.list_dead_letters()
```

## Database Schema Overview

```
sources
  ├── id, name, platform, source_type
  ├── fetch_tier, region, confidence
  ├── url, feed_url, handle
  └── enabled, tags, config

source_health
  ├── source_id, last_success_at, last_failure_at
  ├── last_error_message, last_latency_ms
  └── last_item_count, cursor

raw_items
  ├── source_id, external_id, url
  ├── content_hash, payload_storage_uri
  └── fetched_at, trace_id

articles
  ├── source_id, raw_item_id, cluster_id
  ├── title, content, summary, url, canonical_url
  ├── region, verification_status
  └── metadata_json

clusters
  ├── title, summary, topics
  ├── severity, confidence, source_count
  ├── source_diversity, velocity
  └── region, first_seen_at, latest_seen_at

osint_scores
  ├── target_type, target_id
  ├── source_quality, verification_score
  ├── diversity_score, recency_score
  └── topic_score, final_score

trend_snapshots
  ├── scope, key, count, baseline
  ├── multiplier, level, window_minutes
  └── detected_at

alerts
  ├── title, summary, severity, confidence
  ├── status, cluster_id
  └── matched_rule_ids, reasons
```
