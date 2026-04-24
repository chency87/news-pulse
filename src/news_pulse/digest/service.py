"""Scheduled digest rules, aggregation, and delivery."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import and_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from news_pulse.db.models import (
    Alert,
    AlertSeverity,
    Cluster,
    DigestRule,
    DigestRun,
    NotificationDelivery,
    OSINTScore,
)
from news_pulse.notifications.localization import localize_alert
from news_pulse.notifications.service import ChannelRegistry


@dataclass(frozen=True)
class DigestRunResult:
    """Result of one digest execution attempt."""

    run_id: str | None
    rule_id: str
    status: str
    item_count: int
    delivery_ids: list[str]


def _scheduled_minute(now: datetime) -> datetime:
    """Normalize a timestamp to the cron evaluation minute."""

    if now.tzinfo is None:
        now = now.replace(tzinfo=UTC)
    return now.astimezone(UTC).replace(second=0, microsecond=0)


def _parse_cron_field(field: str, minimum: int, maximum: int) -> set[int]:
    """Parse one small cron field supporting *, lists, ranges, and steps."""

    values: set[int] = set()
    for part in field.split(","):
        token = part.strip()
        if not token:
            raise ValueError("Cron fields cannot contain empty tokens")

        if "/" in token:
            base, step_text = token.split("/", 1)
            step = int(step_text)
            if step <= 0:
                raise ValueError("Cron step must be positive")
        else:
            base = token
            step = 1

        if base == "*":
            start, end = minimum, maximum
        elif "-" in base:
            start_text, end_text = base.split("-", 1)
            start, end = int(start_text), int(end_text)
        else:
            start = end = int(base)

        if start < minimum or end > maximum or start > end:
            raise ValueError(f"Cron value {token!r} is outside {minimum}-{maximum}")

        values.update(range(start, end + 1, step))

    return values


def cron_matches(schedule: str, now: datetime) -> bool:
    """Return whether a five-field cron schedule is due at ``now`` in UTC."""

    aliases = {
        "@hourly": "0 * * * *",
        "@daily": "0 9 * * *",
        "@morning": "0 9 * * *",
        "@evening": "0 18 * * *",
    }
    expression = aliases.get(schedule.strip(), schedule.strip())
    fields = expression.split()
    if len(fields) != 5:
        raise ValueError("Digest schedule must be a five-field cron expression")

    current = _scheduled_minute(now)
    minute, hour, day, month, weekday = fields
    weekday_values = _parse_cron_field(weekday, 0, 7)
    weekday_values = {0 if value == 7 else value for value in weekday_values}
    current_weekday = current.isoweekday() % 7
    return (
        current.minute in _parse_cron_field(minute, 0, 59)
        and current.hour in _parse_cron_field(hour, 0, 23)
        and current.day in _parse_cron_field(day, 1, 31)
        and current.month in _parse_cron_field(month, 1, 12)
        and current_weekday in weekday_values
    )


class DigestService:
    """Manage scheduled news digests."""

    def __init__(self, session: Session):
        self.session = session

    def sync_rules(self, digest_specs: list[dict[str, Any]]) -> tuple[int, int]:
        """Sync digest rules from TOML specs and return (added, updated)."""

        added = 0
        updated = 0

        for spec in digest_specs:
            rule_id = spec.get("id")
            if not isinstance(rule_id, str) or not rule_id:
                continue

            schedule = spec.get("schedule", "@daily")
            if not isinstance(schedule, str) or not schedule:
                raise ValueError("Digest rule schedule must be a non-empty string")
            cron_matches(schedule, datetime(2024, 1, 1, tzinfo=UTC))

            delivery_channels = spec.get("delivery_channels", [])
            if not isinstance(delivery_channels, list):
                raise ValueError("digest delivery_channels must be a list")
            for channel_spec in delivery_channels:
                ChannelRegistry.validate_spec(channel_spec)

            rule = self.session.get(DigestRule, rule_id)
            if rule:
                rule.name = str(spec.get("name", rule.name))
                rule.enabled = bool(spec.get("enabled", rule.enabled))
                rule.schedule = schedule
                rule.window_minutes = int(spec.get("window_minutes", rule.window_minutes))
                rule.max_items = int(spec.get("max_items", rule.max_items))
                rule.emergency_severities = list(
                    spec.get("emergency_severities", rule.emergency_severities)
                )
                rule.include_topics = list(spec.get("include_topics", rule.include_topics))
                rule.min_osint_quality = float(
                    spec.get("min_osint_quality", rule.min_osint_quality)
                )
                rule.delivery_channels = delivery_channels
                updated += 1
            else:
                rule = DigestRule(
                    id=rule_id,
                    name=str(spec.get("name", "Unnamed Digest")),
                    enabled=bool(spec.get("enabled", True)),
                    schedule=schedule,
                    window_minutes=int(spec.get("window_minutes", 720)),
                    max_items=int(spec.get("max_items", 10)),
                    emergency_severities=list(
                        spec.get(
                            "emergency_severities",
                            [AlertSeverity.HIGH.value, AlertSeverity.CRITICAL.value],
                        )
                    ),
                    include_topics=list(spec.get("include_topics", [])),
                    min_osint_quality=float(spec.get("min_osint_quality", 0.0)),
                    delivery_channels=delivery_channels,
                )
                self.session.add(rule)
                added += 1

        self.session.commit()
        return added, updated

    async def run_due(self, now: datetime | None = None) -> list[DigestRunResult]:
        """Run all enabled digest rules whose cron schedule is due."""

        current = _scheduled_minute(now or datetime.now(UTC))
        rules = self.session.execute(select(DigestRule).where(DigestRule.enabled)).scalars().all()
        results: list[DigestRunResult] = []
        for rule in rules:
            if cron_matches(rule.schedule, current):
                results.append(await self.run_rule(rule.id, current))
        return results

    async def run_rule(
        self,
        rule_id: str,
        now: datetime | None = None,
        force: bool = False,
    ) -> DigestRunResult:
        """Run one digest rule once for the current scheduled minute."""

        rule = self.session.get(DigestRule, rule_id)
        if not rule or not rule.enabled:
            return DigestRunResult(None, rule_id, "skipped", 0, [])

        scheduled_for = _scheduled_minute(now or datetime.now(UTC))
        existing = self.session.execute(
            select(DigestRun).where(
                DigestRun.digest_rule_id == rule.id,
                DigestRun.scheduled_for == scheduled_for,
            )
        ).scalar_one_or_none()
        if existing:
            if not force:
                return DigestRunResult(
                    existing.id,
                    rule.id,
                    existing.status,
                    existing.item_count,
                    list(existing.delivery_ids or []),
                )
            base_scheduled_for = scheduled_for
            offset_seconds = 1
            while existing:
                scheduled_for = base_scheduled_for + timedelta(seconds=offset_seconds)
                existing = self.session.execute(
                    select(DigestRun).where(
                        DigestRun.digest_rule_id == rule.id,
                        DigestRun.scheduled_for == scheduled_for,
                    )
                ).scalar_one_or_none()
                offset_seconds += 1

        window_end = _scheduled_minute(now or datetime.now(UTC))
        window_start = window_end - timedelta(minutes=rule.window_minutes)
        clusters = self._collect_clusters(rule, window_start, window_end)
        summary = self._format_summary(rule, clusters, window_start, window_end)

        run = DigestRun(
            digest_rule_id=rule.id,
            scheduled_for=scheduled_for,
            window_start=window_start,
            window_end=window_end,
            status="pending",
            item_count=len(clusters),
            summary=summary,
            delivery_ids=[],
        )
        self.session.add(run)
        try:
            self.session.flush()
        except IntegrityError:
            self.session.rollback()
            existing = self.session.execute(
                select(DigestRun).where(
                    DigestRun.digest_rule_id == rule.id,
                    DigestRun.scheduled_for == scheduled_for,
                )
            ).scalar_one()
            return DigestRunResult(
                existing.id,
                rule.id,
                existing.status,
                existing.item_count,
                list(existing.delivery_ids or []),
            )

        if not clusters:
            run.status = "skipped"
            self.session.add(run)
            self.session.commit()
            return DigestRunResult(run.id, rule.id, run.status, run.item_count, [])

        delivery_ids = await self._deliver(rule, run)
        run.delivery_ids = delivery_ids
        run.status = self._delivery_status(delivery_ids)
        self.session.add(run)
        self.session.commit()
        return DigestRunResult(run.id, rule.id, run.status, run.item_count, delivery_ids)

    def _collect_clusters(
        self,
        rule: DigestRule,
        window_start: datetime,
        window_end: datetime,
    ) -> list[Cluster]:
        stmt = (
            select(Cluster)
            .where(
                Cluster.latest_seen_at >= window_start,
                Cluster.latest_seen_at <= window_end,
                Cluster.severity.not_in(rule.emergency_severities or []),
            )
            .order_by(Cluster.latest_seen_at.desc())
            .limit(rule.max_items * 3)
        )

        candidates = list(self.session.execute(stmt).scalars().all())
        filtered: list[Cluster] = []
        include_topics = set(rule.include_topics or [])
        for cluster in candidates:
            topics = set(cluster.topics or [])
            if include_topics and not include_topics.intersection(topics):
                continue
            if rule.min_osint_quality:
                score = self.session.execute(
                    select(OSINTScore).where(
                        and_(
                            OSINTScore.target_type == "cluster",
                            OSINTScore.target_id == cluster.id,
                        )
                    )
                ).scalar_one_or_none()
                if not score or score.final_score < rule.min_osint_quality:
                    continue
            filtered.append(cluster)
            if len(filtered) >= rule.max_items:
                break
        return filtered

    def _format_summary(
        self,
        rule: DigestRule,
        clusters: list[Cluster],
        window_start: datetime,
        window_end: datetime,
    ) -> str:
        window = f"{window_start.isoformat()} to {window_end.isoformat()}"
        if not clusters:
            return f"No non-emergency news matched digest rule {rule.name} for {window}."

        lines = [f"{rule.name}: {len(clusters)} non-emergency updates for {window}."]
        for index, cluster in enumerate(clusters, start=1):
            topic_text = ", ".join(cluster.topics or ["untagged"])
            summary = (cluster.summary or "").strip()
            detail = f"{index}. {cluster.title} [{cluster.severity}; {topic_text}]"
            if summary:
                detail = f"{detail} - {summary[:240]}"
            lines.append(detail)
        return "\n".join(lines)

    async def _deliver(self, rule: DigestRule, run: DigestRun) -> list[str]:
        if not rule.delivery_channels:
            return []

        alert = Alert(
            id=f"digest:{run.id}",
            title=f"News Digest: {rule.name}",
            summary=run.summary,
            severity=AlertSeverity.LOW.value,
            confidence=1.0,
            osint_quality_score=0.0,
            reasons=[f"Digest rule {rule.id} scheduled for {run.scheduled_for.isoformat()}"],
            matched_rule_ids=[rule.id],
            created_at=datetime.now(UTC),
        )

        delivery_ids: list[str] = []
        seen: set[tuple[str, str, str | None]] = set()
        localized_alerts: dict[str | None, Alert] = {None: alert}
        for channel_spec in rule.delivery_channels:
            resolved = ChannelRegistry.resolve_spec(channel_spec)
            key = (resolved.channel_type, resolved.destination, resolved.target_language)
            if key in seen:
                continue
            seen.add(key)

            delivery = NotificationDelivery(
                alert_id=None,
                channel=resolved.channel_type,
                destination=resolved.destination,
                status="pending",
            )
            self.session.add(delivery)
            self.session.flush()

            channel = ChannelRegistry.get(resolved.channel_type)
            if resolved.target_language not in localized_alerts:
                localized_alerts[resolved.target_language] = await localize_alert(
                    alert,
                    resolved.target_language,
                )
            success, error = await channel.send(
                localized_alerts[resolved.target_language],
                resolved.destination,
            )
            if success:
                delivery.status = "delivered"
                delivery.delivered_at = datetime.now(UTC)
            else:
                delivery.status = "failed"
                delivery.last_error = error
                run.last_error = error
            delivery.attempt_count += 1
            self.session.add(delivery)
            delivery_ids.append(delivery.id)

        return delivery_ids

    def _delivery_status(self, delivery_ids: list[str]) -> str:
        if not delivery_ids:
            return "skipped"
        statuses = [
            status
            for status in self.session.execute(
                select(NotificationDelivery.status).where(NotificationDelivery.id.in_(delivery_ids))
            ).scalars()
        ]
        if statuses and all(status == "delivered" for status in statuses):
            return "delivered"
        if any(status == "delivered" for status in statuses):
            return "partial"
        return "failed"
