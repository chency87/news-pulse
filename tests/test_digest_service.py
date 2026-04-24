"""Tests for scheduled digest rules."""

import asyncio
from datetime import UTC, datetime, timedelta

from sqlalchemy.orm import Session

from news_pulse.db.models import Cluster, DigestRule, DigestRun, NotificationDelivery, OSINTScore
from news_pulse.digest.service import DigestService, cron_matches
from news_pulse.notifications.service import ChannelRegistry


def _cluster(db_session: Session, **kwargs) -> Cluster:
    now = kwargs.get("latest_seen_at", datetime(2026, 4, 18, 8, 30, tzinfo=UTC))
    cluster = Cluster(
        title=kwargs.get("title", "Routine update"),
        summary=kwargs.get("summary", "A short summary."),
        first_seen_at=kwargs.get("first_seen_at", now - timedelta(minutes=5)),
        latest_seen_at=now,
        topics=kwargs.get("topics", ["security"]),
        severity=kwargs.get("severity", "medium"),
        confidence=kwargs.get("confidence", 0.75),
        source_count=kwargs.get("source_count", 2),
        source_diversity=kwargs.get("source_diversity", 2),
    )
    db_session.add(cluster)
    db_session.commit()
    return cluster


def test_cron_matches_five_field_schedule() -> None:
    assert cron_matches("0 9 * * *", datetime(2026, 4, 18, 9, 0, tzinfo=UTC))
    assert not cron_matches("0 9 * * *", datetime(2026, 4, 18, 9, 1, tzinfo=UTC))


def test_digest_sync_accepts_typed_delivery_channel(db_session: Session) -> None:
    spec = {
        "id": "daily",
        "name": "Daily Digest",
        "enabled": True,
        "schedule": "0 9 * * *",
        "window_minutes": 1440,
        "max_items": 5,
        "delivery_channels": [
            {
                "type": "wecom",
                "destination": "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=test",
            }
        ],
    }

    added, updated = DigestService(db_session).sync_rules([spec])

    assert (added, updated) == (1, 0)
    rule = db_session.get(DigestRule, "daily")
    assert rule is not None
    assert rule.schedule == "0 9 * * *"
    assert rule.delivery_channels[0]["type"] == "wecom"


def test_digest_run_filters_emergency_clusters_and_delivers(
    db_session: Session,
    monkeypatch,
) -> None:
    sent: list[tuple[str, str]] = []

    class FakeWeComChannel:
        async def send(self, alert, destination: str) -> tuple[bool, str]:
            sent.append((alert.title, destination))
            return True, ""

    monkeypatch.setitem(ChannelRegistry._channels, "wecom", FakeWeComChannel)

    rule = DigestRule(
        id="daily",
        name="Daily Digest",
        enabled=True,
        schedule="0 9 * * *",
        window_minutes=1440,
        max_items=10,
        emergency_severities=["high", "critical"],
        include_topics=["security"],
        delivery_channels=[
            {
                "type": "wecom",
                "destination": "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=test",
            }
        ],
    )
    db_session.add(rule)
    included = _cluster(db_session, title="Medium update", severity="medium")
    _cluster(db_session, title="Critical update", severity="critical")

    result = asyncio.run(
        DigestService(db_session).run_rule("daily", datetime(2026, 4, 18, 9, 0, tzinfo=UTC))
    )

    assert result.status == "delivered"
    assert result.item_count == 1
    assert len(result.delivery_ids) == 1
    assert sent == [
        (
            "News Digest: Daily Digest",
            "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=test",
        )
    ]
    run = db_session.get(DigestRun, result.run_id)
    assert run is not None
    assert "Medium update" in run.summary
    assert "Critical update" not in run.summary
    assert included.title in run.summary
    delivery = db_session.get(NotificationDelivery, result.delivery_ids[0])
    assert delivery is not None
    assert delivery.alert_id is None
    assert delivery.status == "delivered"


def test_digest_run_is_idempotent_for_scheduled_minute(
    db_session: Session,
    monkeypatch,
) -> None:
    send_count = 0

    class FakeWeComChannel:
        async def send(self, alert, destination: str) -> tuple[bool, str]:
            nonlocal send_count
            send_count += 1
            return True, ""

    monkeypatch.setitem(ChannelRegistry._channels, "wecom", FakeWeComChannel)

    db_session.add(
        DigestRule(
            id="daily",
            name="Daily Digest",
            enabled=True,
            schedule="0 9 * * *",
            window_minutes=1440,
            max_items=10,
            delivery_channels=[
                {
                    "type": "wecom",
                    "destination": "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=test",
                }
            ],
        )
    )
    _cluster(db_session)

    service = DigestService(db_session)
    now = datetime(2026, 4, 18, 9, 0, tzinfo=UTC)
    first = asyncio.run(service.run_rule("daily", now))
    second = asyncio.run(service.run_rule("daily", now))

    assert first.run_id == second.run_id
    assert send_count == 1


def test_digest_run_force_creates_second_delivery(
    db_session: Session,
    monkeypatch,
) -> None:
    send_count = 0

    class FakeWeComChannel:
        async def send(self, alert, destination: str) -> tuple[bool, str]:
            nonlocal send_count
            send_count += 1
            return True, ""

    monkeypatch.setitem(ChannelRegistry._channels, "wecom", FakeWeComChannel)

    db_session.add(
        DigestRule(
            id="daily",
            name="Daily Digest",
            enabled=True,
            schedule="0 9 * * *",
            window_minutes=1440,
            max_items=10,
            delivery_channels=[
                {
                    "type": "wecom",
                    "destination": "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=test",
                }
            ],
        )
    )
    _cluster(db_session)

    service = DigestService(db_session)
    now = datetime(2026, 4, 18, 9, 0, tzinfo=UTC)
    first = asyncio.run(service.run_rule("daily", now))
    second = asyncio.run(service.run_rule("daily", now, force=True))

    assert first.run_id != second.run_id
    assert send_count == 2


def test_digest_run_skips_delivery_when_no_clusters(
    db_session: Session,
    monkeypatch,
) -> None:
    send_count = 0

    class FakeWeComChannel:
        async def send(self, alert, destination: str) -> tuple[bool, str]:
            nonlocal send_count
            send_count += 1
            return True, ""

    monkeypatch.setitem(ChannelRegistry._channels, "wecom", FakeWeComChannel)
    db_session.add(
        DigestRule(
            id="daily",
            name="Daily Digest",
            enabled=True,
            schedule="0 9 * * *",
            window_minutes=1440,
            max_items=10,
            delivery_channels=[
                {
                    "type": "wecom",
                    "destination": "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=test",
                }
            ],
        )
    )
    db_session.commit()

    result = asyncio.run(
        DigestService(db_session).run_rule("daily", datetime(2026, 4, 18, 9, 0, tzinfo=UTC))
    )

    assert result.status == "skipped"
    assert result.delivery_ids == []
    assert send_count == 0


def test_digest_filters_by_min_osint_quality(db_session: Session) -> None:
    rule = DigestRule(
        id="quality",
        name="Quality Digest",
        enabled=True,
        schedule="0 9 * * *",
        window_minutes=1440,
        max_items=10,
        min_osint_quality=0.8,
    )
    db_session.add(rule)
    low = _cluster(db_session, title="Low score")
    high = _cluster(db_session, title="High score")
    db_session.add_all(
        [
            OSINTScore(target_type="cluster", target_id=low.id, final_score=0.5),
            OSINTScore(target_type="cluster", target_id=high.id, final_score=0.9),
        ]
    )
    db_session.commit()

    clusters = DigestService(db_session)._collect_clusters(
        rule,
        datetime(2026, 4, 17, 9, 0, tzinfo=UTC),
        datetime(2026, 4, 18, 9, 0, tzinfo=UTC),
    )

    assert [cluster.title for cluster in clusters] == ["High score"]
