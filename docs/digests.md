# Digests

The digest layer batches non-emergency news into scheduled summaries. It is
separate from immediate alerts:

- Alert rules create and deliver urgent messages as soon as clusters or trends
  match.
- Digest rules collect recent non-emergency clusters and deliver one scheduled
  summary.

## Rule File

Digest rules live in `news_pulse_rules.toml` beside alert rules:

```toml
[[digests]]
id = "wecom-daily-news"
name = "WeCom Daily News Digest"
enabled = true
schedule = "0 9 * * *"
window_minutes = 1440
max_items = 12
emergency_severities = ["high", "critical"]
include_topics = ["conflict", "security", "politics", "technology", "health"]
min_osint_quality = 0.0

[[digests.delivery_channels]]
type = "wecom"
destination = "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=YOUR_WECOM_KEY"
target_language = "zh-CN"
```

The schedule is evaluated in UTC. Five-field cron expressions are supported
with `*`, comma lists, ranges, and step values. Short aliases are also
available: `@hourly`, `@daily`, `@morning`, and `@evening`.

Weekday values use standard cron numbering: `0` or `7` is Sunday, `1` is
Monday.

## Sync And Run

Sync alert, digest, audience, and push policy rules from the same file:

```bash
uv run news-pulse alert-rules-sync --path news_pulse_rules.toml
```

List digest rules:

```bash
uv run news-pulse digest-rules-list
```

Run one digest rule manually:

```bash
uv run news-pulse digest-run wecom-daily-news
```

Use `--force` only when you intentionally want to send another digest for the
same scheduled minute.

## Runtime

`start` runs a digest loop in addition to the ingester, bus, split workers, API,
and dashboard:

```bash
uv run news-pulse start
```

The digest loop checks due rules every 60 seconds by default:

```bash
uv run news-pulse start --digest-interval-seconds 30
```

Existing databases need the new digest tables. Run this once after upgrading:

```bash
uv run news-pulse init-database
```

## Delivery Semantics

Digest delivery reuses the existing notification channels and writes
`NotificationDelivery` audit records with no `alert_id`. The corresponding
`DigestRun` stores the generated summary, item count, delivery IDs, and status.

`target_language` is optional for digest delivery channels. Non-English targets
use the configured LLM provider to translate the digest title and summary before
sending, with original text as a safe fallback if translation is unavailable.

High and critical clusters are excluded by default because those should be
handled by immediate alert rules. Adjust `emergency_severities` only if your
operation uses a different severity policy.
