# Dashboard

News Pulse includes a lightweight operator dashboard served by the FastAPI app.
It is intentionally static HTML, CSS, and browser JavaScript so the current
backend-only project does not need a separate frontend build step.

## Open the Dashboard

Start the API server:

```bash
uv run news-pulse run-api
```

Then open:

```text
http://localhost:8000/dashboard
```

The `/` API identity endpoint remains JSON.

## What It Shows

- System health and storage environment.
- Counts for sources, articles, clusters, and alerts.
- Region/field filters for the live article feed.
- Latest alerts, active clusters, source registry health, and a Trend Radar
  panel backed by `GET /trends`.
- A visible pre-LLM deduplication note so operators understand why repeated
  real-world reports may be grouped or suppressed before summarization.
- Article badges for duplicate/representative status and whether LLM summary
  work was used or skipped.
- A detail-panel "Why This Appeared" section showing enrichment action,
  summary source, LLM decision reason, field, duplicate link, and recorded push
  decisions.

## API Dependencies

The dashboard reads the existing REST endpoints directly:

| Endpoint | Purpose |
|----------|---------|
| `GET /health` | System status and environment |
| `GET /metrics` | Summary counts |
| `GET /articles?limit=40` | Live article feed |
| `GET /articles/{id}` | Article detail with latest decision annotations |
| `GET /decisions/push?candidate_type=article&candidate_id={id}` | Recorded push decisions for the article |
| `GET /clusters?limit=12` | Active correlated story clusters |
| `GET /alerts?limit=12` | Latest alert pressure |
| `GET /sources?limit=30` | Source registry health |
| `GET /sources/{id}/fetch-attempts` | Source fetch history for debugging |
| `GET /trends?limit=20` | Trend velocity snapshots |
| `GET /stream` | Broadcast-only server-sent events for alert updates |

The page renders explicit empty states when the database has no records. If an
endpoint fails, the dashboard keeps rendering the panels that still have data
and shows an endpoint issue count in the live feed header.

The dashboard polls the article feed for new items. It intentionally does not
subscribe to worker task topics such as `article.enriched` or
`cluster.updated`, because those topics are consumed by the pipeline worker.

## Populating Live Wire Locally

The Live Wire panel reads articles from `GET /articles`. Having sources in the
registry is not enough; sources must be fetched and normalized into article
records.

For local operation, run:

```bash
uv run news-pulse start
```

`start` runs migrations, syncs rules, starts the ingester, event bus, split
workers, API, and dashboard together. For a one-shot repair or manual fetch,
use `uv run news-pulse source-fetch <source-id>`.

## Design Notes

The visual direction follows the local `news-alert` reference repository:
dense command-desk layout, editorial typography, region tabs, source/status
badges, and compact operator panels. The implementation stays within this
repository's existing FastAPI structure instead of adding React or Next.js.
