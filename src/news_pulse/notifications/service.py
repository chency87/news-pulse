"""Notification delivery service with multiple channels."""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from news_pulse.db.models import Alert, AlertRule, NotificationDelivery
from news_pulse.notifications.localization import localize_alert


@dataclass(frozen=True)
class ResolvedChannelSpec:
    """Normalized notification channel configuration."""

    channel_type: str
    destination: str
    target_language: str | None = None


class NotificationChannel(ABC):
    """Base class for notification channels."""

    @abstractmethod
    async def send(self, alert: Alert, destination: str) -> tuple[bool, str]:
        """Send notification and return (success, error_message)."""
        pass


class WebhookChannel(NotificationChannel):
    """Send notifications via generic webhooks."""

    async def send(self, alert: Alert, destination: str) -> tuple[bool, str]:
        """Send via webhook."""
        payload = {
            "id": alert.id,
            "title": alert.title,
            "summary": alert.summary,
            "severity": alert.severity,
            "confidence": alert.confidence,
            "osint_quality_score": alert.osint_quality_score,
            "reasons": alert.reasons,
            "matched_rule_ids": alert.matched_rule_ids,
            "created_at": alert.created_at.isoformat(),
        }

        try:
            async with httpx.AsyncClient() as client:
                response = await client.post(destination, json=payload, timeout=10)
                response.raise_for_status()
            return True, ""
        except httpx.HTTPError as e:
            return False, str(e)


class WeComWebhookChannel(NotificationChannel):
    """Send notifications to WeCom/WeChat Work robot webhooks."""

    @staticmethod
    def build_payload(alert: Alert) -> dict[str, dict[str, str] | str]:
        """Build a WeCom robot markdown payload."""

        content = (
            f"**{alert.title}**\n"
            f">Severity: {alert.severity}\n"
            f">Confidence: {alert.confidence:.0%}\n"
            f">OSINT Score: {alert.osint_quality_score:.2f}\n\n"
            f"{alert.summary[:800]}"
        )
        return {
            "msgtype": "markdown",
            "markdown": {"content": content},
        }

    async def send(self, alert: Alert, destination: str) -> tuple[bool, str]:
        """Send to a WeCom/WeChat Work robot webhook."""

        try:
            async with httpx.AsyncClient() as client:
                response = await client.post(
                    destination,
                    json=self.build_payload(alert),
                    timeout=10,
                )
                response.raise_for_status()
            return True, ""
        except httpx.HTTPError as e:
            return False, str(e)


class SlackChannel(NotificationChannel):
    """Send notifications to Slack."""

    async def send(self, alert: Alert, destination: str) -> tuple[bool, str]:
        """Send to Slack webhook."""
        severity_emoji = {
            "low": ":information_source:",
            "medium": ":warning:",
            "high": ":fire:",
            "critical": ":rotating_light:",
        }
        emoji = severity_emoji.get(alert.severity, ":bell:")

        blocks = [
            {
                "type": "header",
                "text": {
                    "type": "plain_text",
                    "text": f"{emoji} {alert.title[:100]}",
                },
            },
            {
                "type": "section",
                "fields": [
                    {"type": "mrkdwn", "text": f"*Severity:*\n{alert.severity}"},
                    {"type": "mrkdwn", "text": f"*Confidence:*\n{alert.confidence:.0%}"},
                ],
            },
        ]

        if alert.summary:
            blocks.append({
                "type": "section",
                "text": {"type": "mrkdwn", "text": alert.summary[:500]},
            })

        blocks.append({
            "type": "context",
            "elements": [
                {"type": "mrkdwn", "text": f"*OSINT Score:* {alert.osint_quality_score:.2f}"},
                {"type": "mrkdwn", "text": f"*Created:* {alert.created_at.isoformat()}"},
            ],
        })

        payload = {"blocks": blocks}

        try:
            async with httpx.AsyncClient() as client:
                response = await client.post(destination, json=payload, timeout=10)
                response.raise_for_status()
            return True, ""
        except httpx.HTTPError as e:
            return False, str(e)


class TelegramChannel(NotificationChannel):
    """Send notifications to Telegram."""

    async def send(self, alert: Alert, destination: str) -> tuple[bool, str]:
        """Send to Telegram Bot API."""
        severity_emoji = {
            "low": "ℹ️",
            "medium": "⚠️",
            "high": "🔥",
            "critical": "🚨",
        }
        emoji = severity_emoji.get(alert.severity, "🔔")

        text = f"{emoji} *{alert.title}*\n\n"
        text += f"*Severity:* {alert.severity}\n"
        text += f"*Confidence:* {alert.confidence:.0%}\n"
        if alert.summary:
            text += f"\n{alert.summary[:300]}"
        text += f"\n\n_OSINT Score: {alert.osint_quality_score:.2f}_"

        payload = {
            "text": text,
            "parse_mode": "Markdown",
            "disable_web_page_preview": True,
        }

        try:
            async with httpx.AsyncClient() as client:
                response = await client.post(
                    f"{destination}/sendMessage", json=payload, timeout=10
                )
                response.raise_for_status()
            return True, ""
        except httpx.HTTPError as e:
            return False, str(e)


class EmailChannel(NotificationChannel):
    """Send notifications via email (stub - requires SMTP config)."""

    async def send(self, alert: Alert, destination: str) -> tuple[bool, str]:
        """Email delivery requires SMTP configuration."""
        return False, "Email channel requires SMTP configuration"


class ChannelRegistry:
    """Registry of notification channels."""

    _channels: dict[str, type[NotificationChannel]] = {
        "webhook": WebhookChannel,
        "wecom": WeComWebhookChannel,
        "slack": SlackChannel,
        "telegram": TelegramChannel,
        "email": EmailChannel,
    }

    @classmethod
    def get(cls, channel_type: str) -> NotificationChannel:
        """Get a channel instance."""
        if channel_type not in cls._channels:
            raise ValueError(f"Unknown channel: {channel_type}")
        return cls._channels[channel_type]()

    @classmethod
    def resolve_spec(cls, spec: Any) -> ResolvedChannelSpec:
        """Normalize an explicit channel table."""

        if isinstance(spec, dict):
            channel_type = spec.get("type")
            destination = spec.get("destination")
            target_language = spec.get("target_language", spec.get("language"))
            if not isinstance(channel_type, str) or not channel_type:
                raise ValueError("Delivery channel table requires a non-empty type")
            if not isinstance(destination, str) or not destination:
                raise ValueError("Delivery channel table requires a non-empty destination")
            if target_language is not None and (
                not isinstance(target_language, str) or not target_language.strip()
            ):
                raise ValueError("Delivery channel target_language must be a non-empty string")
            if channel_type not in cls._channels:
                raise ValueError(f"Unknown channel: {channel_type}")
            return ResolvedChannelSpec(
                channel_type=channel_type,
                destination=destination,
                target_language=(
                    target_language.strip() if isinstance(target_language, str) else None
                ),
            )

        raise ValueError("Delivery channel must be a table with type and destination")

    @classmethod
    def validate_spec(cls, spec: Any) -> None:
        """Validate one delivery channel spec."""

        resolved = cls.resolve_spec(spec)
        cls.get(resolved.channel_type)

class NotificationDispatcher:
    """Dispatch alerts to external channels."""

    def __init__(self, session: Session):
        self.session = session

    async def deliver_alert(self, alert_id: str) -> list[str]:
        """Deliver one alert and return delivery record IDs."""
        alert = self.session.get(Alert, alert_id)
        if not alert:
            return []

        delivery_ids = []
        channels: dict[str, set[tuple[str, str | None]]] = {}

        for rule_id in alert.matched_rule_ids:
            rule = self.session.get(AlertRule, rule_id)
            if not rule:
                continue
            for channel_spec in rule.delivery_channels:
                resolved = ChannelRegistry.resolve_spec(channel_spec)
                if resolved.channel_type not in channels:
                    channels[resolved.channel_type] = set()
                channels[resolved.channel_type].add(
                    (resolved.destination, resolved.target_language)
                )

        localized_alerts: dict[str | None, Alert] = {None: alert}
        for channel_type, destinations in channels.items():
            for destination, target_language in destinations:
                delivery = NotificationDelivery(
                    alert_id=alert.id,
                    channel=channel_type,
                    destination=destination,
                    status="pending",
                )
                self.session.add(delivery)
                self.session.flush()

                channel = ChannelRegistry.get(channel_type)
                if target_language not in localized_alerts:
                    localized_alerts[target_language] = await localize_alert(
                        alert,
                        target_language,
                    )
                success, error = await channel.send(
                    localized_alerts[target_language],
                    destination,
                )

                if success:
                    delivery.status = "delivered"
                    delivery.delivered_at = datetime.now(UTC)
                else:
                    delivery.status = "failed"
                    delivery.last_error = error

                delivery.attempt_count += 1
                self.session.add(delivery)
                delivery_ids.append(delivery.id)

        self.session.commit()
        return delivery_ids

    async def retry_failed(self, alert_id: str) -> list[str]:
        """Retry failed deliveries for an alert."""
        deliveries = self.session.execute(
            select(NotificationDelivery).where(
                NotificationDelivery.alert_id == alert_id,
                NotificationDelivery.status == "failed",
            )
        ).scalars().all()

        alert = self.session.get(Alert, alert_id)
        if not alert:
            return []

        delivery_ids = []
        for delivery in deliveries:
            channel = ChannelRegistry.get(delivery.channel)
            success, error = await channel.send(alert, delivery.destination or "")

            if success:
                delivery.status = "delivered"
                delivery.delivered_at = datetime.now(UTC)
                delivery.last_error = None
            else:
                delivery.status = "failed"
                delivery.last_error = error

            delivery.attempt_count += 1
            self.session.add(delivery)
            delivery_ids.append(delivery.id)

        self.session.commit()
        return delivery_ids
