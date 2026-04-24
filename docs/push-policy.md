# Push Policy

The push policy module is the decision layer for richer notification behavior.
It is separate from delivery side effects in the current implementation.

Use it to define:

- breaking-news rules,
- emergency rules,
- field monitors,
- keyword and entity watches,
- monitor-to-digest queue intent,
- reusable delivery audiences.

## Current Scope

The current slice supports rule persistence, TOML sync, validation, deterministic
matching, side-effect-free evaluation, explicit decision recording, and dry-run
explanation. It does not yet route live alert or digest delivery through
`PushPolicyEngine`.

For end-to-end delivery today, configure:

- `[[rules]]` for immediate alert pushes, including WeCom/webhook/etc. delivery
  channels.
- `[[digests]]` for scheduled summaries to WeCom/webhook/etc.

`[[push_rules]]` are currently for richer policy evaluation, explanation, and
future routing integration. They are synced at startup but are not yet the live
delivery router.

## Audiences

Audiences group reusable delivery channels and quiet-hours metadata:

```toml
[[audiences]]
id = "security-team"
name = "Security Team"
enabled = true

[audiences.quiet_hours]
start = "22:00"
end = "07:00"
timezone = "UTC"

[[audiences.delivery_channels]]
type = "wecom"
destination = "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=YOUR_WECOM_KEY"
```

## Push Rules

Push rules describe what should happen when a candidate matches.

```toml
[[push_rules]]
id = "breaking-conflict-security"
name = "Breaking Conflict/Security"
enabled = true
mode = "immediate"
priority = "breaking"
dedupe_key = "cluster"
cooldown_minutes = 20
audiences = ["security-team"]

[push_rules.match]
fields = ["conflict_security"]
topics = ["conflict", "security"]
min_source_diversity = 2
min_confidence = 0.65
min_velocity = 1.5

[push_rules.package]
template = "breaking_card"
include_sources = true
include_why = true
```

Supported modes:

- `immediate`: matching candidates produce a `push_now` decision.
- `monitor`: matching candidates produce `monitor_only`, unless
  `[push_rules.monitor].queue_for_digest = true`.
- `digest`: matching candidates produce a `queue_digest` decision.

Supported priorities:

- `low`
- `normal`
- `breaking`
- `emergency`

Emergency priority produces an `escalate` decision.

## Match Conditions

The matcher supports structured and text-derived fields:

- `fields`, `fields_all`, `fields_none`
- `topics`, `topics_all`, `topics_none`
- `entities_any`, `entities_all`, `entities_none`
- `keywords_any`, `keywords_all`, `keywords_none`
- `regions`, `source_regions`, `source_types`, `source_tiers`, `source_ids`
- `severities`
- `min_confidence`, `min_osint_quality`
- `min_source_count`, `min_source_diversity`
- `min_velocity`, `min_trend_multiplier`
- `verification_status`
- `language`

Keyword matching is deterministic: text is Unicode-normalized, case-folded, and
matched with phrase boundaries.

## Sync And Inspect

Sync all rule blocks from the same rule file:

```bash
uv run news-pulse alert-rules-sync --path news_pulse_rules.toml
```

List push policy rules:

```bash
uv run news-pulse push-rules-list
```

Dry-run rules against a real candidate:

```bash
uv run news-pulse rules-explain article <article-id>
uv run news-pulse rules-explain cluster <cluster-id>
uv run news-pulse rules-explain trend <trend-id>
```

Dry-runs do not mutate the database by default. Add `--persist` when an
operator wants to write the matched decisions to the `push_decisions` ledger for
audit/debugging:

```bash
uv run news-pulse rules-explain article <article-id> --persist
```

Recorded push decisions are available through:

```bash
curl "http://localhost:8000/decisions/push?candidate_type=article&candidate_id=<article-id>"
```

## Implementation Notes

`PushPolicyEngine.evaluate(candidate)` returns `PushDecision` objects. These
objects are safe to test and inspect because no notification is sent and no
ledger row is written during evaluation. Use
`PushPolicyEngine.record_decisions(...)` as an explicit second step when a
decision should become auditable.

Future phases should route existing alert creation and digest queueing through
these decisions, then add suppression enforcement.
