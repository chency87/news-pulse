# REST API

FastAPI-based HTTP API for managing News Pulse.

## Endpoints

### Web

| Method | Path | Description |
|--------|------|-------------|
| GET | `/` | API identity JSON |
| GET | `/dashboard` | Operator dashboard webpage |

### Sources

| Method | Path | Description |
|--------|------|-------------|
| GET | `/sources` | List sources |
| POST | `/sources` | Create source |
| GET | `/sources/{id}` | Get source |
| GET | `/sources/{id}/fetch-attempts` | Get source fetch history |
| DELETE | `/sources/{id}` | Delete source |

### Articles

| Method | Path | Description |
|--------|------|-------------|
| GET | `/articles` | List articles |
| GET | `/articles/{id}` | Get one article with latest decision annotations |

### Clusters

| Method | Path | Description |
|--------|------|-------------|
| GET | `/clusters` | List clusters |

### Alerts

| Method | Path | Description |
|--------|------|-------------|
| GET | `/alerts` | List alerts |
| PATCH | `/alerts/{id}/status` | Update status |

### System

| Method | Path | Description |
|--------|------|-------------|
| GET | `/health` | Health check |
| GET | `/health/deep` | Component health check |
| GET | `/metrics` | System metrics |
| GET | `/trends` | Active trends |

### Decisions

| Method | Path | Description |
|--------|------|-------------|
| GET | `/decisions/enrichment` | List enrichment decision ledger rows |
| GET | `/decisions/enrichment/{id}` | Get one enrichment decision |
| GET | `/decisions/push` | List recorded push policy decisions |
| GET | `/decisions/push/{id}` | Get one push policy decision |

### Stream

| Method | Path | Description |
|--------|------|-------------|
| GET | `/stream/alerts` | SSE real-time alerts |

## Request/Response Examples

### Create Source

```bash
curl -X POST http://localhost:8000/sources \
  -H "Content-Type: application/json" \
  -d '{
    "name": "BBC World",
    "platform": "rss",
    "source_type": "news-org",
    "feed_url": "http://feeds.bbci.co.uk/news/world/rss.xml",
    "confidence": 85
  }'
```

### Response

```json
{
  "id": "abc123",
  "name": "BBC World",
  "platform": "rss",
  "source_type": "news-org",
  "fetch_tier": "T2",
  "region": "all",
  "confidence": 85,
  "enabled": true,
  "baseline_posts_per_day": null
}
```

### List Metrics

```bash
curl http://localhost:8000/metrics
```

```json
{
  "sources": 10,
  "articles": 500,
  "clusters": 50,
  "alerts": 5
}
```

### Inspect Article Decisions

```bash
curl "http://localhost:8000/articles/<article-id>"
curl "http://localhost:8000/decisions/enrichment?article_id=<article-id>"
curl "http://localhost:8000/decisions/push?candidate_type=article&candidate_id=<article-id>"
```

Article responses include the latest lightweight `enrichment_decision` and
`prefilter` annotations for dashboard badges. The `/decisions/*` endpoints
return append-only ledger records for operator debugging and audit trails.

## Server-Sent Events

```javascript
const es = new EventSource("/stream/alerts");
es.onmessage = (event) => {
  const alert = JSON.parse(event.data);
  console.log("New alert:", alert);
};
```

## Running

```bash
# Local full system
uv run news-pulse start

# Production
uv run news-pulse run-api --host 0.0.0.0 --port 8000

# Development with reload
uv run news-pulse run-api --reload
```
