# Configuration

Reference for all configuration options.

## Precedence

Configuration is loaded in this order:

1. Environment variables
2. `.env`
3. TOML file selected by `NEWS_PULSE_CONFIG`, or repo-root `news_pulse.toml`
4. Built-in defaults

Keep secrets in environment variables or deployment secret stores. The checked-in
TOML file should contain safe defaults only.

## Central TOML File

Default path: `news_pulse.toml`

Override path:

```bash
NEWS_PULSE_CONFIG=/etc/news-pulse/news_pulse.toml
```

Example:

```toml
[app]
name = "news-pulse"
environment = "development"
log_level = "INFO"

[database]
url = "sqlite:///./data/news_pulse.db"

[redis]
url = "redis://localhost:6379"

[broker]
transport = "redis"
ingest_bind = "tcp://127.0.0.1:5555"
events_bind = "tcp://127.0.0.1:5556"
tasks_bind = "tcp://127.0.0.1:5558"

[ingestion]
source_fetch_timeout_seconds = 20.0
default_fetch_interval_seconds = 300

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

[storage]
mode = "metadata_only"

[llm]
provider = "openai"
api_key = ""
model = "gpt-4o-mini"
base_url = "http://localhost:8081"
max_tokens = 500
temperature = 0.3
timeout_seconds = 120.0
article_excerpt_chars = 900
batch_max_items = 3
batch_max_prompt_chars = 1800

[llm.extra_body]
provider = "codex"
# Optional provider-specific request parameters.
```

## Environment Variables

### Database

| Variable | Default | Description |
|----------|---------|-------------|
| `DATABASE_URL` | `sqlite:///./data/news_pulse.db` | SQLAlchemy connection string |

### Redis

| Variable | Description |
|----------|-------------|
| `REDIS_URL` | Redis connection string (e.g., `redis://localhost:6379`) |

### ZeroMQ

| Variable | Default | Description |
|----------|---------|-------------|
| `ZMQ_INGEST_BIND` | `tcp://127.0.0.1:5555` | Ingest binding address |
| `ZMQ_EVENTS_BIND` | `tcp://127.0.0.1:5556` | Broadcast events binding address |
| `ZMQ_TASKS_BIND` | `tcp://127.0.0.1:5558` | Worker task queue binding address |

### LLM (Optional)

| Variable | Default | Description |
|----------|---------|-------------|
| `LLM_PROVIDER` | `openai` | API shape provider: openai, anthropic, ollama, openrouter |
| `LLM_API_KEY` | - | API key |
| `LLM_MODEL` | `gpt-4o-mini` | Model name |
| `LLM_BASE_URL` | - | Custom endpoint URL |
| `LLM_MAX_TOKENS` | `500` | Max response tokens |
| `LLM_TEMPERATURE` | `0.3` | Sampling temperature |
| `LLM_TIMEOUT_SECONDS` | `120` | Request timeout |
| `LLM_ARTICLE_EXCERPT_CHARS` | `900` | Max content characters per article sent to batch summarization |
| `LLM_BATCH_MAX_ITEMS` | `3` | Max articles per batch LLM request |
| `LLM_BATCH_MAX_PROMPT_CHARS` | `1800` | Approximate title/content character budget per batch LLM request |

### Application

| Variable | Default | Description |
|----------|---------|-------------|
| `APP_NAME` | `news-pulse` | Application name |
| `ENVIRONMENT` | `development` | Environment |
| `LOG_LEVEL` | `INFO` | Logging level |

### Storage

| Variable | Default | Description |
|----------|---------|-------------|
| `STORAGE_MODE` | `metadata_only` | Payload storage: metadata_only, standard, full |
| `SOURCE_FETCH_TIMEOUT_SECONDS` | `20.0` | HTTP request timeout |
| `DEFAULT_FETCH_INTERVAL_SECONDS` | `300` | Default fetch interval |

### Prefilter

| TOML Key | Default | Description |
|----------|---------|-------------|
| `prefilter.enabled` | `true` | Run deterministic field grouping and duplicate checks before LLM work |
| `prefilter.duplicate_window_hours` | `24` | Recent article window for duplicate fingerprint checks |
| `prefilter.similarity_threshold` | `0.62` | Same-field near-duplicate score required before suppressing a rewritten article |

### LLM Policy

| TOML Key | Default | Description |
|----------|---------|-------------|
| `llm_policy.enabled` | `true` | Use deterministic enrichment decisions before calling LLM |
| `llm_policy.min_content_chars_for_llm` | `40` | Shorter articles use original text or deterministic summary |
| `llm_policy.high_value_fields` | conflict/security, politics, economy, health, climate/disaster, technology | Representative articles in these fields can call LLM |
| `llm_policy.low_value_fields` | `["general"]` | Representative articles in these fields skip LLM by default |
| `llm_policy.force_llm_fields` | `[]` | Fields that always use LLM when not duplicate |
| `llm_policy.skip_llm_fields` | `[]` | Fields that never use LLM when not duplicate |

## Delivery Language

Delivery channels may include an optional `target_language` field:

```toml
[[rules.delivery_channels]]
type = "wecom"
destination = "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=YOUR_WECOM_KEY"
target_language = "zh-CN"
```

When omitted, delivered alert and digest text stays in the original language.
When set to a non-English target, News Pulse uses the configured LLM provider to
translate the delivered title and summary with a news-specific prompt that
preserves facts, names, organizations, locations, numbers, dates, URLs,
severity, and uncertainty. If translation is unavailable, the system sends the
original text instead of failing delivery.

## Settings Class

```python
from news_pulse.config import get_settings

settings = get_settings()
print(settings.llm_provider)
print(settings.storage_mode)
```

## .env File Example

```bash
# Required
REDIS_URL=redis://localhost:6379

# Database (optional, defaults to sqlite)
DATABASE_URL=sqlite:///./data/news_pulse.db

# ZeroMQ (optional, defaults shown)
BROKER_TRANSPORT=redis
ZMQ_INGEST_BIND=tcp://127.0.0.1:5555
ZMQ_EVENTS_BIND=tcp://127.0.0.1:5556
ZMQ_TASKS_BIND=tcp://127.0.0.1:5558

# LLM (optional)
LLM_PROVIDER=openai
LLM_API_KEY=your-api-key
LLM_MODEL=gpt-4o-mini
LLM_BASE_URL=http://localhost:8081

# Application
LOG_LEVEL=INFO
ENVIRONMENT=development
```
