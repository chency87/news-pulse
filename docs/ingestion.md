# Ingestion

The ingestion module handles source management, raw item persistence, source
health updates, and fetch coordination.

## Components

### Source Registry

CRUD operations for news sources:

```python
from news_pulse.ingestion.source_registry import SourceRegistry

registry = SourceRegistry(session)

# Create source
source = registry.create(
    name="BBC World",
    platform="rss",
    source_type="news-org",
    feed_url="http://feeds.bbci.co.uk/news/world/rss.xml",
    region="all",
    confidence=85,
)

# List sources
sources = registry.list(platform="rss", enabled=True)

# Health tracking
health = registry.get_health(source_id)
registry.update_health(source_id, last_success_at=now, last_item_count=5)
```

### Source Catalog Sync

The packaged `news-alert` catalog can seed the database with the broader source
set:

```bash
uv run news-pulse source-catalog-sync
```

The catalog currently contains 668 sources: Bluesky, RSS, Telegram, Reddit,
Mastodon, and YouTube. Sync is idempotent and keyed by stable catalog ids, so
running it repeatedly updates changed metadata without creating duplicates.
Catalog sources are imported disabled by default. Use `--enabled` only if the
runtime and database can fetch that many sources, or enable selected sources
after review.

### Payload Storage

Configurable storage modes are selected by `storage.mode` in
`news_pulse.toml` or the `STORAGE_MODE` environment variable:

- **metadata_only** (default): URL + title/summary only
- **standard**: metadata with additional display fields
- **full**: Raw payloads for replay

```python
from news_pulse.ingestion.light_store import create_payload_store

store = create_payload_store("metadata_only")
uri = store.put(item_id, payload, content_type)
payload = store.get(uri)
```

`IngestionService.create(session)` uses the same storage mode selection and is
the normal entrypoint for CLI and worker code.

### Ingestion Service

Coordinates fetching and persistence:

```python
from news_pulse.ingestion.service import IngestionService

service = IngestionService.create(session)
items = await service.fetch_source(source_id, trace_id="fetch-123")
```

## Source Model

| Field | Type | Description |
|-------|------|-------------|
| `id` | UUID | Unique identifier |
| `name` | str | Display name |
| `platform` | str | Connector type (rss, web, etc.) |
| `source_type` | str | Category (news-org, osint, etc.) |
| `fetch_tier` | str | T1/T2/T3 priority |
| `region` | str | Geographic focus |
| `confidence` | int | Trust score 0-100 |
| `enabled` | bool | Active status |

## Fetch Flow

1. Scheduler triggers fetch for tier
2. IngestionService fetches all enabled sources in tier
3. Connector fetches raw items
4. Deduplication by external_id or content_hash
5. RawItem persisted with the configured payload storage mode
6. Source health metrics updated
7. `raw.item.created` event is available for pipeline processing
