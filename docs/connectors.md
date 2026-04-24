# Connectors

The connectors module provides a pluggable architecture for fetching news from multiple source platforms.

## Overview

Each connector implements the `SourceConnector` protocol and is registered via the `ConnectorRegistry` decorator. This allows easy addition of new source types without modifying existing code.

## Available Connectors

| Platform | Description | Config Required |
|----------|-------------|------------------|
| `rss` | RSS/Atom feed fetcher | `feed_url` |
| `web` | Generic HTML page scraper | `url` |
| `api` | REST API endpoint fetcher | `url`, `auth` |
| `bluesky` | Bluesky public author feeds via AT Protocol | `handle`, optional `pds_url` |
| `telegram` | Telegram channel messages | `channel_id`, `handle`, or `feed_url`; optional `bot_token` |
| `mastodon` | Mastodon public account posts | `handle`, `instance_url` |
| `webhook` | Inbound webhook receiver | `webhook_secret` |
| `manual` | Manual entry source | none |
| `reddit` | Reddit subreddit/user | `handle`, `user_agent` |
| `youtube` | YouTube channel videos or RSS feeds | `channel_id` + `api_key`, or `feed_url` |

## Usage

### Packaged Source Catalog

News Pulse includes an adapted source catalog from `/workspaces/news-alert`.
It contains 668 sources across Bluesky, RSS, Telegram, Reddit, Mastodon, and
YouTube.

```bash
uv run news-pulse source-catalog-sync
```

The sync is idempotent and uses stable catalog ids. Existing catalog sources are
updated in place; user-created sources are not deleted. Catalog sources are
imported disabled by default so local SQLite deployments do not immediately
fetch hundreds of sources. Use `--enabled` only when the database/runtime can
handle that volume, or enable selected sources after review.

Imported Bluesky sources use the public Bluesky API. Imported Telegram sources
use public `t.me/s/...` preview pages when no bot token is configured. Imported
YouTube sources fall back to their RSS feed when no YouTube API key is present.

### Fetching a Source

```python
from news_pulse.connectors import get_connector

connector = get_connector("rss")
source = session.get(Source, source_id)

result = await connector.fetch(source)
for item in result.items:
    print(f"Title: {item.title}")
```

### Adding a New Connector

```python
from news_pulse.connectors.base import BaseConnector, FetchResult, ConnectorRegistry

@ConnectorRegistry.register("my_platform")
class MyConnector(BaseConnector):
    platform = "my_platform"

    def validate_config(self, source: Source) -> None:
        if not source.url:
            raise ConfigurationError("URL required")

    async def fetch(self, source: Source, cursor=None) -> FetchResult:
        # Fetch logic here
        return FetchResult(items=[], cursor={})
```

## Architecture

```
ConnectorRegistry
    │
    ├── get(platform) → BaseConnector
    ├── list_platforms() → list[str]
    └── register(platform) → decorator
```

## Key Classes

- `BaseConnector`: Base class with HTTP client, validation
- `ConnectorRawItem`: Dataclass for raw fetched items
- `FetchResult`: Container for items, cursor, warnings
- `ConfigurationError`: Raised for invalid config
