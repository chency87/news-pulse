# Pipeline

The pipeline module coordinates the event-driven processing flow.

## Pipeline Stages

```
raw.item.created → normalize → enrich → cluster → score → trend → alert
```

| Stage | Handler | Output |
|-------|---------|--------|
| 1 | handle_raw_item_created | article.normalized |
| 2 | handle_article_normalized | article.enriched |
| 3 | handle_article_enriched | cluster.updated |
| 4 | handle_cluster_updated | score.updated |
| 5 | handle_score_updated | trend.updated |

## Usage

```python
from news_pulse.pipeline.workers import (
    handle_raw_item_created,
    handle_article_normalized,
    handle_article_enriched,
    handle_cluster_updated,
    handle_score_updated,
)

# Process raw item
result = handle_raw_item_created(
    RawItemCreatedPayload(raw_item_id="...", source_id="...")
)
```

## Dead Letter Queue

Failed events are tracked for retry:

```python
from news_pulse.pipeline.events import DeadLetterService, PipelineEventService

# List failed
dlq = DeadLetterService(session)
messages = dlq.list_dead_letters()

# Replay
dlq.replay(event_id)
dlq.replay_all(message_type="article.normalized")

# Delete
dlq.delete(event_id)
dlq.delete_all()
```

## Event Tracking

PipelineEventService tracks each message:

```python
service = PipelineEventService(session)

# Create
event = service.create(
    message_id="msg-123",
    message_type="article.normalized",
    trace_id="trace-456",
    payload={...}
)

# Update status
service.mark_started(event.id)
service.mark_completed(event.id, result={...})
service.mark_failed(event.id, error="...")
service.move_to_dead_letter(event.id, error="...")

# Query
pending = service.get_pending()
failed = service.get_failed()
by_trace = service.get_by_trace(trace_id)
```
