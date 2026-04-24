"""Alert rule evaluation contracts."""

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from news_pulse.db.models import Alert, AlertRule, Cluster, OSINTScore, TrendSnapshot
from news_pulse.notifications.service import ChannelRegistry

_TREND_CONDITION_KEYS = {"scope", "key", "min_multiplier"}


def _condition_list(conditions: dict[str, object], key: str) -> list[Any]:
    value = conditions.get(key)
    return value if isinstance(value, list) else []


def _condition_float(conditions: dict[str, object], key: str, default: float = 0.0) -> float:
    value = conditions.get(key, default)
    return float(value) if isinstance(value, int | float) else default


class AlertRuleEngine:
    """Evaluate rule conditions against cluster and trend updates."""

    def __init__(self, session: Session):
        self.session = session

    def evaluate_cluster(self, cluster_id: str) -> list[str]:
        """Create alerts for matching enabled rules and return alert IDs."""

        cluster = self.session.get(Cluster, cluster_id)
        if not cluster:
            return []

        score = self.session.execute(
            select(OSINTScore)
            .where(OSINTScore.target_type == "cluster", OSINTScore.target_id == cluster_id)
            .order_by(OSINTScore.created_at.desc())
            .limit(1)
        ).scalar_one_or_none()

        rules = self.session.execute(select(AlertRule).where(AlertRule.enabled)).scalars().all()
        created_alert_ids = []

        for rule in rules:
            conditions = rule.conditions
            if not conditions:
                continue

            # Check topics
            if "topics" in conditions:
                if not set(_condition_list(conditions, "topics")) & set(cluster.topics):
                    continue

            # Check OSINT score
            if "min_osint_quality" in conditions and score:
                if score.final_score < _condition_float(conditions, "min_osint_quality"):
                    continue

            alert = Alert(
                cluster_id=cluster.id,
                title=cluster.title,
                summary=cluster.summary or "",
                severity=cluster.severity,
                confidence=cluster.confidence,
                osint_quality_score=score.final_score if score else 0,
                reasons=[f"Cluster {cluster.id} matched rule {rule.id}"],
                matched_rule_ids=[rule.id],
            )
            self.session.add(alert)
            self.session.flush()
            created_alert_ids.append(alert.id)

        self.session.commit()
        return created_alert_ids


    def evaluate_trend(self, trend_snapshot_id: str) -> list[str]:
        """Create alerts for matching trend rules and return alert IDs."""

        snapshot = self.session.get(TrendSnapshot, trend_snapshot_id)
        if not snapshot:
            return []

        rules = self.session.execute(select(AlertRule).where(AlertRule.enabled)).scalars().all()
        created_alert_ids = []

        for rule in rules:
            conditions = rule.conditions
            if not conditions:
                continue
            if not _TREND_CONDITION_KEYS & set(conditions):
                continue

            # Check for scope match (e.g., 'region', 'topic')
            if "scope" in conditions and conditions["scope"] != snapshot.scope:
                continue

            # Check for key match (e.g., 'us', 'conflict')
            if "key" in conditions and conditions["key"] != snapshot.key:
                continue

            # Check for multiplier/velocity
            min_multiplier = _condition_float(conditions, "min_multiplier")
            if snapshot.multiplier < min_multiplier:
                continue

            alert = Alert(
                title=f"Trend detected for {snapshot.scope}: {snapshot.key}",
                summary=(
                    f"Activity level {snapshot.level} ({snapshot.multiplier:.2f}x baseline) "
                    f"with {snapshot.count} items in the last {snapshot.window_minutes} minutes."
                ),
                severity="medium",
                confidence=0.8,
                osint_quality_score=0,  # Not applicable for trend alerts
                reasons=[f"Trend snapshot {snapshot.id} matched rule {rule.id}"],
                matched_rule_ids=[rule.id],
            )
            self.session.add(alert)
            self.session.flush()
            created_alert_ids.append(alert.id)

        self.session.commit()
        return created_alert_ids

    def suppress_duplicate_alerts(self, candidate_alert_ids: list[str]) -> list[str]:
        """Apply suppression windows and return alerts that should be delivered."""

        alerts_to_deliver = []
        for alert_id in candidate_alert_ids:
            alert = self.session.get(Alert, alert_id)
            if not alert or not alert.matched_rule_ids:
                continue

            rule_id = alert.matched_rule_ids[0]
            rule = self.session.get(AlertRule, rule_id)
            if not rule or not rule.suppression_window_minutes:
                alerts_to_deliver.append(alert_id)
                continue

            window_start = datetime.now(UTC) - timedelta(minutes=rule.suppression_window_minutes)
            stmt = (
                select(Alert)
                .where(
                    Alert.title == alert.title,
                    Alert.created_at >= window_start,
                    Alert.id != alert.id,
                )
            )
            duplicate = next(
                (
                    candidate
                    for candidate in self.session.execute(stmt).scalars()
                    if rule_id in (candidate.matched_rule_ids or [])
                ),
                None,
            )

            if duplicate is None:
                alerts_to_deliver.append(alert_id)

        return alerts_to_deliver

    def sync_rules(self, rules_spec: list[dict[str, Any]]) -> tuple[int, int]:
        """Sync rules from a list of specs and return (added, updated)."""
        
        added = 0
        updated = 0
        
        for spec in rules_spec:
            rule_id = spec.get("id")
            if not rule_id:
                continue
            delivery_channels = spec.get("delivery_channels", [])
            if not isinstance(delivery_channels, list):
                raise ValueError("delivery_channels must be a list")
            for channel_spec in delivery_channels:
                ChannelRegistry.validate_spec(channel_spec)
                
            rule = self.session.get(AlertRule, rule_id)
            if rule:
                # Update existing
                rule.name = spec.get("name", rule.name)
                rule.enabled = spec.get("enabled", rule.enabled)
                rule.conditions = spec.get("conditions", rule.conditions)
                rule.suppression_window_minutes = spec.get(
                    "suppression_window_minutes",
                    rule.suppression_window_minutes,
                )
                rule.delivery_channels = delivery_channels
                updated += 1
            else:
                # Create new
                rule = AlertRule(
                    id=rule_id,
                    name=spec.get("name", "Unnamed Rule"),
                    enabled=spec.get("enabled", True),
                    conditions=spec.get("conditions", {}),
                    suppression_window_minutes=spec.get("suppression_window_minutes", 60),
                    delivery_channels=delivery_channels,
                )
                self.session.add(rule)
                added += 1
        
        self.session.commit()
        return added, updated
