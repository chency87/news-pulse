# Deployment

Guide for deploying News Pulse in production.

## Prerequisites

- Python 3.12+
- `uv` for local development and locked dependency resolution
- Redis
- SQLite (development) or PostgreSQL (production)
- Optional: OpenAI/Anthropic API key for LLM features

## Local Development

```bash
# Install
uv sync

# Prepare news_pulse.toml, news_pulse_rules.toml, and sources.
# Then start the automated local system.
uv run news-pulse start
```

The API is available at `http://localhost:8000`; the operator dashboard is
available at `http://localhost:8000/dashboard`.

For production-style process separation, run `uv run alembic upgrade head` and
`uv run news-pulse alert-rules-sync --path news_pulse_rules.toml` during
deployment, then run `run-bus`, the split worker commands, and `run-api` as
independent services and schedule ingestion explicitly.

## Docker Compose

```yaml
version: '3.8'

services:
  redis:
    image: redis:7-alpine
    ports:
      - "6379:6379"

  api:
    build: .
    ports:
      - "8000:8000"
    depends_on:
      - redis
    environment:
      - REDIS_URL=redis://redis:6379
      - DATABASE_URL=postgresql://user:pass@db:5432/newspulse
    volumes:
      - ./data:/app/data

  worker:
    build: .
    command: news-pulse run-fetch-worker
    depends_on:
      - redis
      - api
    environment:
      - REDIS_URL=redis://redis:6379

  bus:
    build: .
    command: news-pulse run-bus
    ports:
      - "5556:5556"

volumes:
  data:
```

## Production Checklist

- [ ] Set `ENVIRONMENT=production`
- [ ] Use PostgreSQL for DATABASE_URL
- [ ] Configure REDIS_URL
- [ ] Set LLM_API_KEY if using AI features
- [ ] Configure LOG_LEVEL=WARNING
- [ ] Set STORAGE_MODE=standard or full
- [ ] Enable monitoring/observability
- [ ] Set up reverse proxy (nginx)
- [ ] Configure TLS/SSL
- [ ] Render docs with `uv run mkdocs build --strict`

## Health Checks

```bash
# API health
curl http://localhost:8000/health
curl http://localhost:8000/health/deep

# CLI health
uv run news-pulse health
uv run news-pulse runtime-smoke

# Redis
redis-cli ping
```

## Integration Validation

Before deploying a larger change, run the in-process integration test and the
startup smoke checks:

```bash
uv run pytest tests/test_end_to_end_integration.py
uv run pytest
uv run news-pulse rules-validate --path news_pulse_rules.toml
uv run news-pulse runtime-smoke --no-check-llm
uv run mkdocs build --strict
```

The end-to-end test uses a static source connector and fake webhook channel, so
it validates ingestion, normalization, enrichment, clustering, scoring, trend
creation, alert generation, and delivery records without calling external
networks.

## Scaling

- Run split workers: `uv run news-pulse run-fetch-worker`, `uv run news-pulse run-normalize-worker`, `uv run news-pulse run-enrichment-worker`
- Bind the event bus publicly only behind trusted network controls: `uv run news-pulse run-bus --address tcp://0.0.0.0:5556`
- Use PostgreSQL for concurrent writes
