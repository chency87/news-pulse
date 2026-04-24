"""Pipeline event persistence and handling."""

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from news_pulse.db.base import new_id
from news_pulse.db.models import PipelineEvent


class PipelineEventService:
    """Track and manage pipeline events for observability and replay."""

    STATUS_PENDING = "pending"
    STATUS_PROCESSING = "processing"
    STATUS_COMPLETED = "completed"
    STATUS_FAILED = "failed"
    STATUS_DEAD_LETTER = "dead_letter"

    def __init__(self, session: Session) -> None:
        self.session = session

    def create(
        self,
        message_id: str,
        message_type: str,
        trace_id: str,
        payload: dict[str, Any],
    ) -> PipelineEvent:
        """Create a new pipeline event."""
        event = PipelineEvent(
            id=new_id(),
            message_id=message_id,
            message_type=message_type,
            trace_id=trace_id,
            payload=payload,
            status=self.STATUS_PENDING,
        )
        self.session.add(event)
        self.session.commit()
        return event

    def mark_started(self, event_id: str) -> None:
        """Mark event as processing."""
        event = self.session.get(PipelineEvent, event_id)
        if event:
            event.status = self.STATUS_PROCESSING
            self.session.commit()

    def mark_completed(
        self,
        event_id: str,
        result: dict[str, Any] | None = None,
    ) -> None:
        """Mark event as completed."""
        event = self.session.get(PipelineEvent, event_id)
        if event:
            event.status = self.STATUS_COMPLETED
            if result:
                event.payload = {**event.payload, **result}
            self.session.commit()

    def mark_failed(
        self,
        event_id: str,
        error: str,
    ) -> None:
        """Mark event as failed."""
        event = self.session.get(PipelineEvent, event_id)
        if event:
            event.status = self.STATUS_FAILED
            event.error = error
            self.session.commit()

    def move_to_dead_letter(
        self,
        event_id: str,
        error: str,
    ) -> None:
        """Move failed event to dead letter."""
        event = self.session.get(PipelineEvent, event_id)
        if event:
            event.status = self.STATUS_DEAD_LETTER
            event.error = error
            self.session.commit()

    def get_pending(self, stage: str | None = None) -> list[PipelineEvent]:
        """Get pending events."""
        stmt = select(PipelineEvent).where(
            PipelineEvent.status == self.STATUS_PENDING
        )
        if stage:
            stmt = stmt.where(PipelineEvent.message_type == stage)
        return list(self.session.execute(stmt).scalars().all())

    def get_failed(self) -> list[PipelineEvent]:
        """Get failed events."""
        stmt = select(PipelineEvent).where(
            PipelineEvent.status.in_([self.STATUS_FAILED, self.STATUS_DEAD_LETTER])
        )
        return list(self.session.execute(stmt).scalars().all())

    def get_dead_letter(self) -> list[PipelineEvent]:
        """Get dead letter events."""
        stmt = select(PipelineEvent).where(
            PipelineEvent.status == self.STATUS_DEAD_LETTER
        )
        return list(self.session.execute(stmt).scalars().all())

    def retry(self, event_id: str) -> PipelineEvent:
        """Retry a failed event by resetting its status."""
        event = self.session.get(PipelineEvent, event_id)
        if not event:
            raise ValueError(f"Event not found: {event_id}")

        if event.status not in [self.STATUS_FAILED, self.STATUS_DEAD_LETTER]:
            raise ValueError(f"Event {event_id} is not failed: {event.status}")

        new_event = PipelineEvent(
            id=new_id(),
            message_id=event.message_id,
            message_type=event.message_type,
            trace_id=event.trace_id,
            payload=event.payload,
            status=self.STATUS_PENDING,
        )
        self.session.add(new_event)
        self.session.commit()
        return new_event

    def get_by_trace(self, trace_id: str) -> list[PipelineEvent]:
        """Get all events for a trace."""
        stmt = select(PipelineEvent).where(
            PipelineEvent.trace_id == trace_id
        )
        return list(self.session.execute(stmt).scalars().all())

    def get_by_message(self, message_id: str) -> list[PipelineEvent]:
        """Get all events for a message."""
        stmt = select(PipelineEvent).where(
            PipelineEvent.message_id == message_id
        )
        return list(self.session.execute(stmt).scalars().all())


class DeadLetterService:
    """Manage dead letter queue for failed messages."""

    def __init__(self, session: Session) -> None:
        self.session = session
        self.events = PipelineEventService(session)

    def list_dead_letters(
        self,
        limit: int = 100,
        message_type: str | None = None,
    ) -> list[PipelineEvent]:
        """List dead letter messages."""
        stmt = select(PipelineEvent).where(
            PipelineEvent.status == PipelineEventService.STATUS_DEAD_LETTER
        )
        if message_type:
            stmt = stmt.where(PipelineEvent.message_type == message_type)
        stmt = stmt.order_by(PipelineEvent.created_at.desc()).limit(limit)
        return list(self.session.execute(stmt).scalars().all())

    def replay(self, event_id: str) -> PipelineEvent:
        """Replay a dead letter message."""
        return self.events.retry(event_id)

    def replay_all(self, message_type: str | None = None) -> int:
        """Replay all dead letter messages."""
        dead_letters = self.list_dead_letters(message_type=message_type)
        replayed = 0
        for event in dead_letters:
            self.replay(event.id)
            replayed += 1
        return replayed

    def delete(self, event_id: str) -> None:
        """Delete a dead letter message."""
        event = self.session.get(PipelineEvent, event_id)
        if event:
            self.session.delete(event)
            self.session.commit()

    def delete_all(self, message_type: str | None = None) -> int:
        """Delete all dead letter messages."""
        dead_letters = self.list_dead_letters(message_type=message_type)
        deleted = 0
        for event in dead_letters:
            self.session.delete(event)
            deleted += 1
        self.session.commit()
        return deleted