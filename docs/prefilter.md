# Prefilter

The prefilter module performs deterministic grouping before LLM-backed
enrichment. Its job is to reduce repeated summarization and downstream duplicate
pushes without making risky fuzzy merges.

## Behavior

- Assigns each article to a coarse field such as `conflict_security`, `politics`,
  `economy`, `health`, `climate_disaster`, `technology`, or `general`.
- Builds a stable fingerprint from normalized title and leading content tokens.
- Scores same-field candidates with token overlap and token-bigram overlap to
  catch near-duplicate rewrites.
- Marks an article as a duplicate only when there is positive evidence:
  matching canonical URL, matching fingerprint in the same field, or same-field
  similarity above the configured threshold.
- Stores results under `Article.metadata_json["prefilter"]`.
- Sets `Article.duplicate_of_article_id` when a representative article is found.

## LLM Guardrail

Duplicate articles skip LLM summary generation. If the representative article
already has a summary, the duplicate reuses that summary.

## Configuration

```toml
[prefilter]
enabled = true
duplicate_window_hours = 24
similarity_threshold = 0.62
```

## Pipeline Position

```text
normalize -> prefilter -> enrich -> cluster -> score -> trend -> alert
```
