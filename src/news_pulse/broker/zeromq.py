"""ZeroMQ broker primitives.

The first implementation uses ZeroMQ for low-latency local realtime fan-out and
Redis for durable coordination/idempotency. For production durability, workers
must persist state before publishing the next message.
"""

from collections.abc import Iterator

import zmq
from pydantic import BaseModel

from news_pulse.broker.messages import MessageEnvelope


class ZeroMQPublisher:
    """Publish JSON envelopes over a ZeroMQ PUB socket."""

    def __init__(self, bind_address: str) -> None:
        self.bind_address = bind_address
        self._context = zmq.Context.instance()
        self._socket = self._context.socket(zmq.PUB)
        self._socket.bind(bind_address)

    def publish(self, topic: str, envelope: MessageEnvelope[BaseModel]) -> None:
        """Publish an envelope to subscribers of `topic`."""

        self._socket.send_multipart(
            [topic.encode("utf-8"), envelope.model_dump_json().encode("utf-8")]
        )

    def close(self) -> None:
        self._socket.close(linger=0)


class ZeroMQSubscriber:
    """Subscribe to JSON envelopes over a ZeroMQ SUB socket."""

    def __init__(self, connect_address: str, topics: list[str]) -> None:
        self.connect_address = connect_address
        self.topics = topics
        self._context = zmq.Context.instance()
        self._socket = self._context.socket(zmq.SUB)
        self._socket.connect(connect_address)
        for topic in topics:
            self._socket.setsockopt_string(zmq.SUBSCRIBE, topic)

    def listen(self) -> Iterator[tuple[str, bytes]]:
        """Yield raw topic/body pairs forever."""

        while True:
            topic, body = self._socket.recv_multipart()
            yield topic.decode("utf-8"), body

    def close(self) -> None:
        self._socket.close(linger=0)

