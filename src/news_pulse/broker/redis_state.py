"""Redis-backed coordination and state management."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime
from typing import Any

from redis import Redis

from news_pulse.config import get_settings


def get_redis() -> Redis:
    """Get Redis client from settings."""
    settings = get_settings()
    if not settings.redis_url:
        raise ValueError("REDIS_URL not configured")
    return Redis.from_url(settings.redis_url, decode_responses=True)


class RedisIdempotencyStore:
    """Track processed message IDs for idempotent processing."""

    def __init__(self, redis: Redis | None = None, ttl_seconds: int = 86_400) -> None:
        self.redis = redis or get_redis()
        self.ttl_seconds = ttl_seconds

    def is_processed(self, message_id: str) -> bool:
        """Check if message was already processed."""
        key = f"idempotent:{message_id}"
        return bool(self.redis.exists(key))

    def mark_processed(self, message_id: str, result: str | None = None) -> None:
        """Mark message as processed."""
        key = f"idempotent:{message_id}"
        value = result or datetime.now().isoformat()
        self.redis.setex(key, self.ttl_seconds, value)

    def get_result(self, message_id: str) -> str | None:
        """Get processing result if exists."""
        key = f"idempotent:{message_id}"
        return self.redis.get(key)

    def mark_started(self, message_id: str) -> bool:
        """Atomic mark started, returns True if first."""
        key = f"idempotent:{message_id}"
        return bool(self.redis.set(key, "started", nx=True, ex=self.ttl_seconds))

    def mark_completed(self, message_id: str, result: str | None = None) -> None:
        """Mark message as completed."""
        key = f"idempotent:{message_id}"
        value = result or datetime.now().isoformat()
        self.redis.set(key, value, ex=self.ttl_seconds)


class RedisLock:
    """Distributed lock for source fetch coordination."""

    def __init__(self, redis: Redis | None = None) -> None:
        self.redis = redis or get_redis()

    @contextmanager
    def acquire(
        self,
        name: str,
        ttl_seconds: int = 60,
        timeout_seconds: int = 30,
    ) -> Iterator[bool]:
        """Acquire a lock with timeout."""
        key = f"lock:{name}"
        acquired = self.redis.set(key, "1", nx=True, ex=ttl_seconds)
        try:
            yield acquired
        finally:
            if acquired:
                self.redis.delete(key)

    def is_locked(self, name: str) -> bool:
        """Check if a resource is locked."""
        key = f"lock:{name}"
        return bool(self.redis.exists(key))

    def release(self, name: str) -> None:
        """Release a lock."""
        key = f"lock:{name}"
        self.redis.delete(key)


class RateLimiter:
    """Rate limiting for source fetches."""

    def __init__(self, redis: Redis | None = None) -> None:
        self.redis = redis or get_redis()

    def check(self, key: str, max_per_window: int, window_seconds: int) -> bool:
        """Check if under rate limit, increment if allowed."""
        current = self.redis.get(key)
        if current is None:
            self.redis.setex(key, window_seconds, "1")
            return True
        count = int(current)
        if count >= max_per_window:
            return False
        self.redis.incr(key)
        return True

    def get_remaining(self, key: str, max_per_window: int) -> int:
        """Get remaining requests in window."""
        current = self.redis.get(key)
        if current is None:
            return max_per_window
        return max(0, max_per_window - int(current))

    def reset(self, key: str) -> None:
        """Reset rate limit for key."""
        self.redis.delete(key)


class SourceFetchCoordinator:
    """Coordinate source fetches across workers."""

    def __init__(self, redis: Redis | None = None) -> None:
        self.redis = redis or get_redis()
        self.lock = RedisLock(redis)

    def attempt_fetch(self, source_id: str, max_concurrent: int = 1) -> bool:
        """Attempt to start a fetch, returns True if allowed."""
        active_key = f"fetch:active:{source_id}"
        active = self.redis.get(active_key)
        if active:
            active_count = int(active)
            if active_count >= max_concurrent:
                return False

        with self.lock.acquire(f"fetch:{source_id}", ttl_seconds=120) as acquired:
            if not acquired:
                return False

            active = self.redis.get(active_key)
            if active and int(active) >= max_concurrent:
                return False
            self.redis.incr(active_key)
            self.redis.expire(active_key, 120)
            return True

    def complete_fetch(self, source_id: str) -> None:
        """Mark fetch complete."""
        active_key = f"fetch:active:{source_id}"
        self.redis.decr(active_key)

    def get_fetch_status(self, source_id: str) -> dict[str, Any]:
        """Get current fetch status."""
        active_key = f"fetch:active:{source_id}"
        active = self.redis.get(active_key)
        last_key = f"fetch:last:{source_id}"
        last = self.redis.get(last_key)

        return {
            "active": int(active) if active else 0,
            "last_fetch": last,
        }


class DuplicateFilter:
    """Redis-backed filter for skipping already processed content hashes.
    
    Provides a fast O(1) check to avoid expensive database lookups for 
    duplicates during high-volume ingestion.
    """

    def __init__(self, redis: Redis | None = None, ttl_seconds: int = 172_800) -> None:
        self.redis = redis or get_redis()
        self.ttl_seconds = ttl_seconds

    def is_duplicate(self, source_id: str, identity: str) -> bool:
        """Check if this source has already seen this content identity."""
        key = f"dup:{source_id}:{identity}"
        return bool(self.redis.exists(key))

    def mark_seen(self, source_id: str, identity: str) -> None:
        """Mark this identity as seen for this source."""
        key = f"dup:{source_id}:{identity}"
        self.redis.setex(key, self.ttl_seconds, "1")


class BatchBuffer:
    """Buffer for coalescing items before batch processing (e.g. LLM)."""

    def __init__(self, name: str, redis: Redis | None = None) -> None:
        self.redis = redis or get_redis()
        self.key = f"buffer:{name}"

    def push(self, item: str) -> int:
        """Push item to buffer and return current size."""
        return self.redis.rpush(self.key, item)

    def pop_all(self) -> list[str]:
        """Atomically pop all items from the buffer."""
        import uuid
        temp_key = f"{self.key}:tmp:{uuid.uuid4()}"
        if not self.redis.exists(self.key):
            return []
        self.redis.rename(self.key, temp_key)
        items = self.redis.lrange(temp_key, 0, -1)
        self.redis.delete(temp_key)
        return items

    def size(self) -> int:
        """Get current buffer size."""
        return self.redis.llen(self.key)


class BatchSetBuffer:
    """Set-based buffer for unique coalescing (prevents duplicates in batch)."""

    def __init__(self, name: str, redis: Redis | None = None) -> None:
        self.redis = redis or get_redis()
        self.key = f"buffer:set:{name}"

    def push(self, item: str) -> int:
        """Add item to set and return 1 if new, 0 if exists."""
        return self.redis.sadd(self.key, item)

    def pop_all(self) -> list[str]:
        """Atomically pop all items from the set."""
        import uuid
        temp_key = f"{self.key}:tmp:{uuid.uuid4()}"
        if not self.redis.exists(self.key):
            return []
        self.redis.rename(self.key, temp_key)
        items = list(self.redis.smembers(temp_key))
        self.redis.delete(temp_key)
        return items

    def size(self) -> int:
        """Get current set size."""
        return self.redis.scard(self.key)


class PipelineCoordination:
    """Pipeline stage coordination via Redis with priority support."""

    def __init__(self, redis: Redis | None = None) -> None:
        self.redis = redis or get_redis()
        self.idempotency = RedisIdempotencyStore(redis)

    def enqueue(self, stage: str, payload: dict[str, Any], priority: str = "T2") -> None:
        """Enqueue work for a stage with priority tier (T1, T2, T3)."""
        key = f"pipeline:queue:{stage}:{priority}"
        import json

        self.redis.rpush(key, json.dumps(payload))

    def dequeue(self, stage: str) -> dict[str, Any] | None:
        """Dequeue work for a stage, checking priority tiers in order."""
        import json

        # Priority order: T1 (High) -> T2 (Standard) -> T3 (Low/Bulk)
        for priority in ["T1", "T2", "T3"]:
            key = f"pipeline:queue:{stage}:{priority}"
            result = self.redis.lpop(key)
            if result:
                return json.loads(result)

        return None

    def queue_length(self, stage: str) -> int:
        """Get total queue length across all tiers."""
        length = 0
        for priority in ["T1", "T2", "T3"]:
            key = f"pipeline:queue:{stage}:{priority}"
            length += self.redis.llen(key)
        return length


def clear_pipeline_state(redis: Redis | None = None) -> int:
    """Delete queued pipeline work and batch buffers after a local reset."""

    client = redis or get_redis()
    deleted = 0
    for pattern in (
        "pipeline:queue:*",
        "buffer:*",
        "fetch:active:*",
        "lock:fetch:*",
        "dup:*",
    ):
        keys = list(client.scan_iter(match=pattern))
        if keys:
            deleted += int(client.delete(*keys))
    return deleted


redis_lock = RedisLock
__all__ = [
    "get_redis",
    "RedisIdempotencyStore",
    "RedisLock",
    "RateLimiter",
    "DuplicateFilter",
    "BatchBuffer",
    "SourceFetchCoordinator",
    "PipelineCoordination",
    "clear_pipeline_state",
    "redis_lock",
]
