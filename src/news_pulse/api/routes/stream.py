"""Real-time streaming routes."""

import asyncio
import json

from fastapi import APIRouter
from fastapi.responses import StreamingResponse

from news_pulse.broker.events import Event, EventWorker
from news_pulse.broker.topics import Topics

router = APIRouter(tags=["stream"])


def _broadcast_topics(topics: str) -> list[str]:
    """Return only topics that can be observed without consuming task messages."""

    return [
        topic
        for topic in (value.strip() for value in topics.split(","))
        if topic and Topics.is_broadcast(topic)
    ]


@router.get("/stream")
def stream_events(topics: str = "ui.news.updated,alert.created,alert.delivered"):
    """Server-sent events for broadcast pipeline updates."""
    topic_list = _broadcast_topics(topics)

    async def event_generator():
        if not topic_list:
            yield ": no broadcast topics requested\n\n"
            return

        queue: asyncio.Queue = asyncio.Queue()

        class UIEventHandler:
            def __init__(self, q):
                self.q = q

            async def handle_event(self, event: Event) -> None:
                await self.q.put({
                    "topic": event.topic,
                    "payload": event.payload,
                    "timestamp": event.timestamp
                })

        handler = UIEventHandler(queue)
        worker = EventWorker(
            name=f"sse-ui-{id(queue)}",
            topics=topic_list,
        )

        for topic in topic_list:
            worker.register(topic, handler.handle_event)

        try:
            await worker.start()
            # Start the worker loop in the background
            worker_task = asyncio.create_task(worker.run())

            while True:
                try:
                    event_data = await asyncio.wait_for(queue.get(), timeout=30.0)
                    yield f"event: {event_data['topic']}\ndata: {json.dumps(event_data)}\n\n"
                except TimeoutError:
                    yield ": keepalive\n\n"
        except (asyncio.CancelledError, GeneratorExit):
            await worker.stop()
            if 'worker_task' in locals():
                worker_task.cancel()
            raise
        except Exception:
            await worker.stop()
            raise

    return StreamingResponse(event_generator(), media_type="text/event-stream")
