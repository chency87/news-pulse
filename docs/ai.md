# AI / LLM Integration

The AI module provides LLM-powered features for news analysis.

## Supported Providers

| Provider | Model Examples | Notes |
|----------|---------------|-------|
| OpenAI-compatible | gpt-4o, gpt-4o-mini | Default API shape, supports custom base URL |
| Anthropic | claude-3-haiku, claude-3-opus | |
| Ollama | llama3, mistral | Local |
| OpenRouter | openai/gpt-4o-mini | Unified API |

## Configuration

Use the `[llm]` block in `news_pulse.toml` for local defaults. Keep real API
keys in your local TOML, `.env`, or deployment secret store.

```toml
[llm]
provider = "openai"
api_key = ""
model = "gpt-4o-mini"
base_url = "http://localhost:8081"
max_tokens = 500
temperature = 0.3
timeout_seconds = 30.0

[llm.extra_body]
provider = "codex" # codex, gemini, or opencode
# Add any other provider-specific parameters here.
```

For OpenAI-compatible endpoints, News Pulse sends:

- `Authorization: Bearer <api_key>`
- `Content-Type: application/json`
- JSON body fields: `model`, `messages`, `max_tokens`, `temperature`
- Any fields configured under `[llm.extra_body]`, such as `provider = "codex"`

Environment overrides are available for common fields:

```bash
LLM_PROVIDER=openai
LLM_API_KEY=your-api-key
LLM_MODEL=gpt-4o-mini
LLM_BASE_URL=http://localhost:8081
LLM_MAX_TOKENS=500
LLM_TEMPERATURE=0.3
LLM_TIMEOUT_SECONDS=30
```

## Usage

```python
from news_pulse.ai import get_llm_service

llm = get_llm_service()

# Check availability
if llm.is_available():
    # Summarize
    summary = await llm.summarize(article.content)
    
    # Extract entities
    entities = await llm.extract_entities(content)
    # Returns: {"people": [...], "orgs": [...], "locations": [...]}
    
    # Classify
    categories = await llm.classify(content)
    # Returns: ["politics", "security"]
```

## System Prompts

| Task | Prompt |
|------|--------|
| summarize | News analyst - concise summary with key facts |
| extract_entities | Extract as JSON: people, orgs, locations |
| classify | Return category names |
| sentiment | Brief sentiment analysis |
| translate | Translate to English |

## Fallback Behavior

If LLM is unavailable:
- **Summaries**: Truncate to first sentence (200 chars)
- **Entities**: Keyword-based extraction only
- **Classification**: Keyword matching

Before any LLM call, enrichment applies the `[llm_policy]` decision gate from
the runtime config. Duplicates reuse representative work, very short/general
articles can be shown with original deterministic summaries, and only
representative high-value fields call the LLM by default.

## Integration

EnrichmentService automatically uses LLM:

```python
service = EnrichmentService(session, use_llm=True)
service.enrich_article(article_id)
# → Uses LLM only when the enrichment decision allows it
```
