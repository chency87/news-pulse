# Broker (Events)

The broker module provides the event-driven infrastructure for decoupled processing.

## ZeroMQ Pub/Sub

### Topics

| Topic | Description |
|-------|-------------|
| `source.fetch.requested` | Source fetch triggered |
| `source.fetch.completed` | Source fetch finished |
| `source.fetch.failed` | Source fetch error |
| `raw.item.created` | New raw item persisted |
| `article.normalized` | Article created from raw item |
| `article.enriched` | Article enriched with metadata |
| `cluster.updated` | Cluster merged/created |
| `score.updated` | OSINT score calculated |
| `trend.updated` | Trend detected |
| `alert.created` | Alert generated |
| `alert.delivered` | Alert sent to channel |
| `pipeline.error` | Processing error |

### Event Structure

```python
{
    "id": "uuid",
    "topic": "cluster.updated",
    "payload": {...},
    "trace_id": "uuid",
    "correlation_id": "uuid",  # optional
    "timestamp": "2024-01-01T00:00:00Z"
}
```

## Components

### EventBus

Forwarder for events. Publishers send events to the ingest address, and
subscribers receive them from the events address:

```python
from news_pulse.broker.events import EventBus, Event

bus = EventBus(
    publish_address="tcp://127.0.0.1:5555",
    bind_address="tcp://127.0.0.1:5556",
)
await bus.start()

event = Event(topic="cluster.updated", payload={"cluster_id": "..."})
await bus.publish(event)
```

### EventWorker

Subscriber for processing:

```python
from news_pulse.broker.events import EventWorker

worker = EventWorker(
    name="my-worker",
    topics=["cluster.updated", "alert.created"]
)

worker.register("cluster.updated", my_handler)
await worker.start()
await worker.run()
```

### PipelineEventWorker

Pre-configured worker for pipeline stages:

```python
worker = PipelineEventWorker(name="pipeline")
await worker.start()
await worker.run()
```

## Redis State

Redis tracks distributed state:

```python
from news_pulse.broker.redis_state import get_redis

redis = get_redis()
redis.setex("source:health:123", 3600, health_json)
```

## Robustness

Retry logic and error handling:

```python
from news_pulse.broker.robust import with_retry

@with_retry(max_attempts=3, backoff=2.0)
async def fetch_with_retry(source_id):
    return await fetch_source(source_id)
```

Features:
- Exponential backoff
- Circuit breaker
- Metrics collection
