# Enrichment

The enrichment module adds metadata, entities, and summaries to normalized articles.
It runs a deterministic prefilter before LLM-backed work so likely duplicate
articles can reuse representative summaries instead of triggering repeated LLM
summarization.

## Features

- **Region classification**: From source config or content keywords
- **Pre-LLM prefilter**: Field grouping and duplicate marking
- **LLM decision policy**: Determines whether to call LLM, reuse a duplicate,
  fetch full content, or show the original news
- **Entity extraction**: People, organizations, locations via keywords + LLM
- **Topic classification**: Conflict, politics, economics, etc.
- **Severity estimation**: Critical, high, medium, low
- **AI summarization**: LLM-generated summaries (optional)

## Usage

```python
from news_pulse.enrichment.service import EnrichmentService

service = EnrichmentService(session)
service.enrich_article(article_id)
```

## Configuration

```toml
[llm_policy]
enabled = true
min_content_chars_for_llm = 40
high_value_fields = ["conflict_security", "politics", "economy", "health", "climate_disaster", "technology"]
low_value_fields = ["general"]
force_llm_fields = []
skip_llm_fields = []
```

The policy is conservative:

- Duplicates reuse the representative article and skip LLM.
- Weak URL-like content is fetched before deciding.
- Very short articles use the original text as the summary.
- Low-value `general` articles use deterministic summaries.
- High-value representative fields can call LLM for summary and entity extraction.

Each latest decision is stored under
`Article.metadata_json["enrichment_decision"]` for fast article reads. The
system also writes append-only `EnrichmentDecisionRecord` rows so operators can
inspect the decision history through `GET /decisions/enrichment`.

## Processing Steps

1. **Prefilter**: Assign a coarse field and mark likely duplicates
2. **Decision**: Decide whether to reuse, fetch, show original, or call LLM
3. **Region**: Source region or keyword detection
4. **Topics**: Keyword classification
5. **Severity**: Keyword-based estimation
6. **Summary**: Representative reuse, LLM, original text, or deterministic fallback
7. **Entities**: Keyword matching plus optional LLM extraction when the decision allows it

## Entity Model

| Field | Type |
|-------|------|
| `kind` | str (person, org, location, etc.) |
| `canonical_name` | str |
| `aliases` | list[str] |

Article-Entity links store confidence and evidence source.
