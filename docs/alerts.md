# Alerts

The alerts module evaluates rules against clusters and trends to generate
immediate operator notifications. Use alerts for urgent or high-priority
signals; use [digests](digests.md) for scheduled summaries of non-emergency
news. Use [push policy](push-policy.md) rules for richer breaking-news,
emergency, monitor, keyword, and audience routing behavior.

## Alert Rule Engine

Rules define conditions that trigger alerts:

```python
from news_pulse.alerts.service import AlertRuleEngine

engine = AlertRuleEngine(session)

# Evaluate cluster
alert_ids = engine.evaluate_cluster(cluster_id)

# Evaluate trend
alert_ids = engine.evaluate_trend(trend_snapshot_id)
```

## Rule Conditions

**Cluster rules:**
- `topics`: List of required topics
- `min_osint_quality`: Minimum OSINT score

**Trend rules:**
- `scope`: Dimension (region, topic, source)
- `key`: Specific value
- `min_multiplier`: Minimum velocity multiplier

## Suppression

Prevents alert fatigue:

```python
rule = AlertRule(
    conditions={...},
    suppression_window_minutes=60,  # One alert per hour
)
```

The engine checks for recent alerts with same title before delivering.

## Alert Model

| Field | Type | Description |
|-------|------|-------------|
| `title` | str | Alert headline |
| `summary` | str | Context details |
| `severity` | str | low/medium/high/critical |
| `confidence` | float | 0-1 certainty |
| `status` | str | new/reviewing/escalated/resolved |
| `cluster_id` | UUID | Related cluster |
| `matched_rule_ids` | list[str] | Rules triggered |

## Alert Status Flow

```
new → reviewing → relevant/irrelevant
                ↓
            escalated → resolved
```

## Notifications

Alert, digest, audience, and push policy rules are stored in
`news_pulse_rules.toml` and synced into the database:

```bash
uv run news-pulse alert-rules-sync --path news_pulse_rules.toml
```

Normal local operation runs that sync automatically before starting ingestion,
delivery, and digest loops:

```bash
uv run news-pulse start
```

Use explicit typed delivery channel tables for new rules:

```toml
[[rules]]
id = "security-high-prio"
name = "WeCom - Security & Conflict"
enabled = true
suppression_window_minutes = 30

[rules.conditions]
topics = ["conflict", "security"]
min_osint_quality = 0.5

[[rules.delivery_channels]]
type = "wecom"
destination = "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=YOUR_WECOM_KEY"
target_language = "zh-CN"  # optional; omit or use "en" to keep original text
```

Supported delivery channel types:
- `wecom`: WeCom / WeChat Work robot webhook
- `webhook`: generic HTTP JSON webhook
- `slack`: Slack incoming webhook
- `telegram`: Telegram Bot API destination
- `email`: placeholder channel, not deliverable until SMTP config exists

Legacy string URLs are still accepted for existing rules, but typed channel
tables are validated during sync and are the preferred configuration format.

`target_language` is optional. When set to a non-English target such as
`zh-CN`, delivery uses the configured LLM provider to translate the alert title
and summary before sending. If the LLM is unavailable, the original text is
delivered instead of failing the push.

## Alert Versus Digest Policy

Use alert rules for high and critical conditions that should push immediately.
Use digest rules for medium and low severity updates that should be batched by
cron schedule. Digest rules exclude `high` and `critical` severities by default
so urgent items are not duplicated in scheduled summaries.
