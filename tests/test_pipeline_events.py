"""Tests for PipelineEventService and DeadLetterService."""

import pytest
from sqlalchemy.orm import Session

from news_pulse.db.models import PipelineEvent
from news_pulse.pipeline.events import DeadLetterService, PipelineEventService


@pytest.fixture
def event_service(db_session: Session) -> PipelineEventService:
    return PipelineEventService(db_session)


@pytest.fixture
def dlq_service(db_session: Session) -> DeadLetterService:
    return DeadLetterService(db_session)


def test_create_event(event_service: PipelineEventService) -> None:
    event = event_service.create(
        message_id="msg-1",
        message_type="raw.item.created",
        trace_id="trace-1",
        payload={"item_id": "item-1"},
    )

    assert event.id is not None
    assert event.message_id == "msg-1"
    assert event.message_type == "raw.item.created"
    assert event.status == PipelineEventService.STATUS_PENDING


def test_mark_started(event_service: PipelineEventService) -> None:
    event = event_service.create(
        message_id="msg-1",
        message_type="raw.item.created",
        trace_id="trace-1",
        payload={},
    )

    event_service.mark_started(event.id)

    updated = event_service.session.get(PipelineEvent, event.id)
    assert updated.status == PipelineEventService.STATUS_PROCESSING


def test_mark_completed(event_service: PipelineEventService) -> None:
    event = event_service.create(
        message_id="msg-1",
        message_type="raw.item.created",
        trace_id="trace-1",
        payload={},
    )

    event_service.mark_completed(event.id, {"result": "success"})

    updated = event_service.session.get(PipelineEvent, event.id)
    assert updated.status == PipelineEventService.STATUS_COMPLETED
    assert "result" in updated.payload


def test_mark_failed(event_service: PipelineEventService) -> None:
    event = event_service.create(
        message_id="msg-1",
        message_type="raw.item.created",
        trace_id="trace-1",
        payload={},
    )

    event_service.mark_failed(event.id, "Something went wrong")

    updated = event_service.session.get(PipelineEvent, event.id)
    assert updated.status == PipelineEventService.STATUS_FAILED
    assert updated.error == "Something went wrong"


def test_move_to_dead_letter(event_service: PipelineEventService) -> None:
    event = event_service.create(
        message_id="msg-1",
        message_type="raw.item.created",
        trace_id="trace-1",
        payload={},
    )

    event_service.move_to_dead_letter(event.id, "Permanent failure")

    updated = event_service.session.get(PipelineEvent, event.id)
    assert updated.status == PipelineEventService.STATUS_DEAD_LETTER


def test_get_pending(event_service: PipelineEventService) -> None:
    event_service.create("msg-1", "raw.item.created", "trace-1", {})
    event_service.create("msg-2", "article.normalized", "trace-2", {})

    pending = event_service.get_pending()
    assert len(pending) == 2


def test_get_pending_by_stage(event_service: PipelineEventService) -> None:
    event_service.create("msg-1", "raw.item.created", "trace-1", {})
    event_service.create("msg-2", "article.normalized", "trace-2", {})

    pending = event_service.get_pending(stage="raw.item.created")
    assert len(pending) == 1
    assert pending[0].message_type == "raw.item.created"


def test_get_failed(event_service: PipelineEventService) -> None:
    event = event_service.create("msg-1", "raw.item.created", "trace-1", {})
    event_service.mark_failed(event.id, "error")

    failed = event_service.get_failed()
    assert len(failed) == 1


def test_get_dead_letter(event_service: PipelineEventService) -> None:
    event = event_service.create("msg-1", "raw.item.created", "trace-1", {})
    event_service.move_to_dead_letter(event.id, "error")

    dlq = event_service.get_dead_letter()
    assert len(dlq) == 1


def test_retry(event_service: PipelineEventService) -> None:
    event = event_service.create("msg-1", "raw.item.created", "trace-1", {})
    event_service.mark_failed(event.id, "error")

    new_event = event_service.retry(event.id)

    assert new_event.message_id == "msg-1"
    assert new_event.message_type == "raw.item.created"
    assert new_event.status == PipelineEventService.STATUS_PENDING


def test_retry_invalid_status(event_service: PipelineEventService) -> None:
    event = event_service.create("msg-1", "raw.item.created", "trace-1", {})

    with pytest.raises(ValueError):
        event_service.retry(event.id)


def test_retry_nonexistent(event_service: PipelineEventService) -> None:
    with pytest.raises(ValueError):
        event_service.retry("nonexistent")


def test_get_by_trace(event_service: PipelineEventService) -> None:
    event_service.create("msg-1", "raw.item.created", "trace-1", {})
    event_service.create("msg-2", "article.normalized", "trace-1", {})
    event_service.create("msg-3", "article.enriched", "trace-2", {})

    events = event_service.get_by_trace("trace-1")
    assert len(events) == 2


def test_get_by_message(event_service: PipelineEventService) -> None:
    event_service.create("msg-1", "raw.item.created", "trace-1", {})
    event_service.create("msg-1", "article.normalized", "trace-1", {})

    events = event_service.get_by_message("msg-1")
    assert len(events) == 2


def test_dlq_list(dlq_service: DeadLetterService, event_service: PipelineEventService) -> None:
    event = event_service.create("msg-1", "raw.item.created", "trace-1", {})
    event_service.move_to_dead_letter(event.id, "error")

    messages = dlq_service.list_dead_letters()
    assert len(messages) == 1


def test_dlq_replay(dlq_service: DeadLetterService, event_service: PipelineEventService) -> None:
    event = event_service.create("msg-1", "raw.item.created", "trace-1", {})
    event_service.move_to_dead_letter(event.id, "error")

    replayed = dlq_service.replay(event.id)

    assert replayed.status == PipelineEventService.STATUS_PENDING


def test_dlq_delete(dlq_service: DeadLetterService, event_service: PipelineEventService) -> None:
    event = event_service.create("msg-1", "raw.item.created", "trace-1", {})
    event_service.move_to_dead_letter(event.id, "error")

    dlq_service.delete(event.id)

    events = dlq_service.list_dead_letters()
    assert len(events) == 0


def test_dlq_replay_all(
    dlq_service: DeadLetterService, event_service: PipelineEventService
) -> None:
    event1 = event_service.create("msg-1", "raw.item.created", "trace-1", {})
    event_service.move_to_dead_letter(event1.id, "error")

    event2 = event_service.create("msg-2", "article.normalized", "trace-2", {})
    event_service.move_to_dead_letter(event2.id, "error")

    count = dlq_service.replay_all()

    assert count == 2


def test_dlq_delete_all(
    dlq_service: DeadLetterService, event_service: PipelineEventService
) -> None:
    event1 = event_service.create("msg-1", "raw.item.created", "trace-1", {})
    event_service.move_to_dead_letter(event1.id, "error")

    event2 = event_service.create("msg-2", "article.normalized", "trace-2", {})
    event_service.move_to_dead_letter(event2.id, "error")

    count = dlq_service.delete_all()

    assert count == 2
    assert len(dlq_service.list_dead_letters()) == 0
