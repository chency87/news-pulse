# Decision Visibility

News Pulse records high-value automated choices so operators can understand why
an item was summarized, skipped, matched, or queued.

## Enrichment Decisions

During enrichment, the system still writes the latest lightweight decision into
`Article.metadata_json["enrichment_decision"]` for fast article reads. It also
creates append-only `enrichment_decisions` rows with:

- action: `reuse_duplicate`, `show_original`, `llm`, or `fetch_then_decide`
- summary source
- LLM summary/entity permissions
- field and duplicate representative
- deterministic reason

Inspect them through the API:

```bash
curl "http://localhost:8000/decisions/enrichment?article_id=<article-id>"
```

## Push Decisions

`PushPolicyEngine.evaluate(candidate)` remains side-effect-free. It returns
decisions without sending messages and without writing ledger rows. This keeps
policy matching testable and safe for dry-runs.

When an operator wants audit rows, use the explicit record step:

```bash
uv run news-pulse rules-explain article <article-id> --persist
```

Inspect recorded push decisions through:

```bash
curl "http://localhost:8000/decisions/push?candidate_type=article&candidate_id=<article-id>"
```

## Dashboard

The dashboard shows decision badges in the article feed:

- duplicate / representative
- LLM used / LLM skipped

The article detail panel includes a "Why This Appeared" section with the
enrichment action, summary source, LLM reason, detected field, duplicate link,
and recorded push decisions.

## Current Boundary

Push policy decisions are inspectable but are not yet the live notification
router. Existing alert and digest delivery behavior remains unchanged until the
runtime explicitly routes those flows through the push policy layer.

## Source Fetch History

Source health has both latest state and historical attempts. The latest state
still lives in `source_health`; each source fetch also writes a
`source_fetch_attempts` row with status, trace id, latency, total items, new
items, cursor metadata, and error details.

Inspect source fetch history through:

```bash
curl "http://localhost:8000/sources/<source-id>/fetch-attempts"
```
