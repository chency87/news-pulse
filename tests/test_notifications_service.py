"""Tests for notification channel routing and payloads."""

from datetime import UTC, datetime

from sqlalchemy.orm import Session

from news_pulse.db.models import Alert, AlertRule, NotificationDelivery
from news_pulse.ai.service import LLMError
from news_pulse.notifications.service import (
    ChannelRegistry,
    NotificationDispatcher,
    WeComWebhookChannel,
)


def test_wecom_webhook_payload_uses_markdown_message() -> None:
    alert = Alert(
        id="alert-1",
        title="Security alert",
        summary="Important security update.",
        severity="high",
        confidence=0.8,
        osint_quality_score=0.76,
        reasons=["Matched rule"],
        matched_rule_ids=["rule-1"],
        created_at=datetime.now(UTC),
    )

    payload = WeComWebhookChannel.build_payload(alert)

    assert payload["msgtype"] == "markdown"
    assert "markdown" in payload
    assert "Security alert" in payload["markdown"]["content"]
    assert "Important security update." in payload["markdown"]["content"]


def test_channel_registry_resolves_explicit_channel_spec() -> None:
    spec = {
        "type": "wecom",
        "destination": "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=test-key",
    }

    resolved = ChannelRegistry.resolve_spec(spec)

    assert resolved.channel_type == "wecom"
    assert resolved.destination.endswith("key=test-key")


def test_channel_registry_rejects_invalid_explicit_channel_spec() -> None:
    import pytest

    with pytest.raises(ValueError, match="Unknown channel"):
        ChannelRegistry.resolve_spec(
            {
                "type": "pagerduty",
                "destination": "https://example.test/hook",
            }
        )


def test_notification_dispatcher_uses_explicit_channel_type(
    db_session: Session,
    monkeypatch,
) -> None:
    sent: list[tuple[str, str]] = []

    class FakeWeComChannel:
        async def send(self, alert: Alert, destination: str) -> tuple[bool, str]:
            sent.append((alert.id, destination))
            return True, ""

    rule = AlertRule(
        id="rule-1",
        name="WeCom Rule",
        enabled=True,
        conditions={"topics": ["security"]},
        delivery_channels=[
            {
                "type": "wecom",
                "destination": (
                    "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=test-key"
                ),
            }
        ],
    )
    alert = Alert(
        id="alert-1",
        title="Security alert",
        summary="Important security update.",
        severity="high",
        confidence=0.8,
        osint_quality_score=0.76,
        reasons=["Matched rule"],
        matched_rule_ids=[rule.id],
        created_at=datetime.now(UTC),
    )
    db_session.add_all([rule, alert])
    db_session.commit()

    monkeypatch.setitem(ChannelRegistry._channels, "wecom", FakeWeComChannel)

    import asyncio

    delivery_ids = asyncio.run(NotificationDispatcher(db_session).deliver_alert(alert.id))

    assert len(delivery_ids) == 1
    assert sent == [
        (
            alert.id,
            "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=test-key",
        )
    ]
    delivery = db_session.get(NotificationDelivery, delivery_ids[0])
    assert delivery is not None
    assert delivery.channel == "wecom"
    assert delivery.status == "delivered"


def test_notification_dispatcher_localizes_delivery_channel_language(
    db_session: Session,
    monkeypatch,
) -> None:
    sent: list[tuple[str, str]] = []

    class FakeLLMService:
        def is_available(self) -> bool:
            return True

        async def translate_news_delivery(
            self,
            title: str,
            summary: str,
            target_language: str,
        ) -> dict[str, str]:
            return {
                "title": f"{target_language}:{title}",
                "summary": f"{target_language}:{summary}",
            }

    class FakeWebhookChannel:
        async def send(self, alert: Alert, destination: str) -> tuple[bool, str]:
            sent.append((alert.title, alert.summary))
            return True, ""

    rule = AlertRule(
        id="localized-rule",
        name="Localized Rule",
        enabled=True,
        conditions={"topics": ["security"]},
        delivery_channels=[
            {
                "type": "webhook",
                "destination": "https://example.test/webhook",
                "target_language": "zh-CN",
            }
        ],
    )
    alert = Alert(
        id="localized-alert",
        title="Security alert",
        summary="Important security update.",
        severity="high",
        confidence=0.8,
        osint_quality_score=0.76,
        reasons=["Matched rule"],
        matched_rule_ids=[rule.id],
        created_at=datetime.now(UTC),
    )
    db_session.add_all([rule, alert])
    db_session.commit()

    monkeypatch.setitem(ChannelRegistry._channels, "webhook", FakeWebhookChannel)
    monkeypatch.setattr(
        "news_pulse.notifications.localization.get_llm_service",
        lambda: FakeLLMService(),
    )

    import asyncio

    delivery_ids = asyncio.run(NotificationDispatcher(db_session).deliver_alert(alert.id))

    assert len(delivery_ids) == 1
    assert sent == [
        (
            "zh-CN:Security alert",
            "zh-CN:Important security update.",
        )
    ]


def test_notification_dispatcher_falls_back_when_localization_llm_fails(
    db_session: Session,
    monkeypatch,
    caplog,
) -> None:
    sent: list[tuple[str, str]] = []

    class FailingLLMService:
        def is_available(self) -> bool:
            return True

        async def translate_news_delivery(
            self,
            title: str,
            summary: str,
            target_language: str,
        ) -> dict[str, str]:
            raise LLMError("LLM returned an empty delivery translation")

    class FakeWebhookChannel:
        async def send(self, alert: Alert, destination: str) -> tuple[bool, str]:
            sent.append((alert.title, alert.summary))
            return True, ""

    rule = AlertRule(
        id="localized-fallback-rule",
        name="Localized Fallback Rule",
        enabled=True,
        conditions={"topics": ["security"]},
        delivery_channels=[
            {
                "type": "webhook",
                "destination": "https://example.test/webhook",
                "target_language": "zh-CN",
            }
        ],
    )
    alert = Alert(
        id="localized-fallback-alert",
        title="Security alert",
        summary="Important security update.",
        severity="high",
        confidence=0.8,
        osint_quality_score=0.76,
        reasons=["Matched rule"],
        matched_rule_ids=[rule.id],
        created_at=datetime.now(UTC),
    )
    db_session.add_all([rule, alert])
    db_session.commit()

    monkeypatch.setitem(ChannelRegistry._channels, "webhook", FakeWebhookChannel)
    monkeypatch.setattr(
        "news_pulse.notifications.localization.get_llm_service",
        lambda: FailingLLMService(),
    )

    import asyncio

    with caplog.at_level("WARNING"):
        delivery_ids = asyncio.run(NotificationDispatcher(db_session).deliver_alert(alert.id))

    assert len(delivery_ids) == 1
    assert sent == [("Security alert", "Important security update.")]
    assert "Delivery localization skipped" in caplog.text
    assert "Traceback" not in caplog.text
