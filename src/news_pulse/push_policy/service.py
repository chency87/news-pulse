"""Push policy sync, validation, and side-effect-free evaluation."""

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from news_pulse.db.models import Audience, PushDecisionRecord, PushRule
from news_pulse.notifications.service import ChannelRegistry, ResolvedChannelSpec
from news_pulse.push_policy.matcher import matches_conditions
from news_pulse.push_policy.models import CandidateContext, PushAction, PushDecision, PushPriority

VALID_MODES = {"immediate", "monitor", "digest"}
VALID_PRIORITIES: set[PushPriority] = {"low", "normal", "breaking", "emergency"}
VALID_DEDUPE_KEYS = {"cluster", "canonical_url", "semantic", "candidate"}


class PushPolicyEngine:
    """Manage push policy rules and evaluate candidates without delivery side effects."""

    def __init__(self, session: Session):
        self.session = session

    def sync(
        self,
        push_specs: list[dict[str, Any]],
        audience_specs: list[dict[str, Any]] | None = None,
    ) -> tuple[int, int, int, int]:
        """Sync audiences and push rules.

        Returns:
            Tuple of audience_added, audience_updated, push_added, push_updated.
        """

        audience_added, audience_updated = self.sync_audiences(audience_specs or [])
        push_added, push_updated = self.sync_rules(push_specs)
        return audience_added, audience_updated, push_added, push_updated

    def sync_audiences(self, audience_specs: list[dict[str, Any]]) -> tuple[int, int]:
        """Sync reusable delivery audiences."""

        added = 0
        updated = 0
        for spec in audience_specs:
            audience_id = spec.get("id")
            if not isinstance(audience_id, str) or not audience_id:
                continue

            delivery_channels = spec.get("delivery_channels", [])
            if not isinstance(delivery_channels, list):
                raise ValueError("audience delivery_channels must be a list")
            for channel_spec in delivery_channels:
                ChannelRegistry.validate_spec(channel_spec)

            quiet_hours = spec.get("quiet_hours", {})
            if quiet_hours is not None and not isinstance(quiet_hours, dict):
                raise ValueError("audience quiet_hours must be a table")

            audience = self.session.get(Audience, audience_id)
            if audience:
                audience.name = str(spec.get("name", audience.name))
                audience.enabled = bool(spec.get("enabled", audience.enabled))
                audience.quiet_hours = quiet_hours or {}
                audience.delivery_channels = delivery_channels
                updated += 1
            else:
                audience = Audience(
                    id=audience_id,
                    name=str(spec.get("name", "Unnamed Audience")),
                    enabled=bool(spec.get("enabled", True)),
                    quiet_hours=quiet_hours or {},
                    delivery_channels=delivery_channels,
                )
                self.session.add(audience)
                added += 1

        self.session.commit()
        return added, updated

    def sync_rules(self, push_specs: list[dict[str, Any]]) -> tuple[int, int]:
        """Sync push policy rules from TOML specs."""

        added = 0
        updated = 0
        known_audience_ids = {
            audience_id
            for audience_id in self.session.execute(select(Audience.id)).scalars().all()
        }

        for spec in push_specs:
            rule_id = spec.get("id")
            if not isinstance(rule_id, str) or not rule_id:
                continue

            mode = _validated_choice(spec.get("mode", "monitor"), VALID_MODES, "push rule mode")
            priority = _validated_choice(
                spec.get("priority", "normal"),
                VALID_PRIORITIES,
                "push rule priority",
            )
            match_conditions = _table(spec.get("match", {}), "push rule match")
            suppression = _suppression_table(spec)
            packaging = _table(spec.get("package", spec.get("packaging", {})), "push rule package")
            routing = _table(spec.get("routing", {}), "push rule routing")
            monitor = _table(spec.get("monitor", {}), "push rule monitor")
            escalation = _table(spec.get("escalation", {}), "push rule escalation")
            audiences = _string_list(spec.get("audiences", []), "push rule audiences")
            unknown = sorted(set(audiences) - known_audience_ids)
            if unknown:
                raise ValueError(f"Unknown push rule audiences: {', '.join(unknown)}")

            delivery_channels = spec.get("delivery_channels", [])
            if not isinstance(delivery_channels, list):
                raise ValueError("push rule delivery_channels must be a list")
            for channel_spec in delivery_channels:
                ChannelRegistry.validate_spec(channel_spec)

            rule = self.session.get(PushRule, rule_id)
            if rule:
                rule.name = str(spec.get("name", rule.name))
                rule.enabled = bool(spec.get("enabled", rule.enabled))
                rule.mode = mode
                rule.priority = priority
                rule.match_conditions = match_conditions
                rule.suppression = suppression
                rule.packaging = packaging
                rule.routing = routing
                rule.monitor = monitor
                rule.escalation = escalation
                rule.audiences = audiences
                rule.delivery_channels = delivery_channels
                updated += 1
            else:
                rule = PushRule(
                    id=rule_id,
                    name=str(spec.get("name", "Unnamed Push Rule")),
                    enabled=bool(spec.get("enabled", True)),
                    mode=mode,
                    priority=priority,
                    match_conditions=match_conditions,
                    suppression=suppression,
                    packaging=packaging,
                    routing=routing,
                    monitor=monitor,
                    escalation=escalation,
                    audiences=audiences,
                    delivery_channels=delivery_channels,
                )
                self.session.add(rule)
                added += 1

        self.session.commit()
        return added, updated

    def evaluate(self, candidate: CandidateContext) -> list[PushDecision]:
        """Evaluate enabled push rules against one candidate."""

        rules = self.session.execute(select(PushRule).where(PushRule.enabled)).scalars().all()
        decisions: list[PushDecision] = []
        for rule in rules:
            if not matches_conditions(rule.match_conditions or {}, candidate):
                continue
            decisions.append(self._decision_for_rule(rule, candidate))
        return decisions

    def record_decisions(
        self,
        decisions: list[PushDecision],
        metadata: dict[str, object] | None = None,
    ) -> list[str]:
        """Persist already evaluated push decisions as an explicit ledger step."""

        record_ids: list[str] = []
        for decision in decisions:
            record = PushDecisionRecord(
                candidate_type=decision.candidate_type,
                candidate_id=decision.candidate_id,
                rule_id=decision.rule_id,
                action=decision.action,
                priority=decision.priority,
                reason=decision.reason,
                channels=[
                    {
                        "type": channel.channel_type,
                        "destination": channel.destination,
                        "target_language": channel.target_language,
                    }
                    for channel in decision.channels
                ],
                package_template=decision.package_template,
                dedupe_key=decision.dedupe_key,
                metadata_json=metadata or {},
            )
            self.session.add(record)
            self.session.flush()
            record_ids.append(record.id)
        self.session.commit()
        return record_ids

    def _decision_for_rule(self, rule: PushRule, candidate: CandidateContext) -> PushDecision:
        action = _action_for(rule)
        package_template = str((rule.packaging or {}).get("template", _default_template(action)))
        dedupe_key = str((rule.suppression or {}).get("dedupe_key", "candidate"))
        channels = self._resolve_channels(rule)
        return PushDecision(
            candidate_type=candidate.candidate_type,
            candidate_id=candidate.candidate_id,
            rule_id=rule.id,
            action=action,
            priority=_priority(rule.priority),
            reason=f"Candidate {candidate.candidate_id} matched push rule {rule.id}",
            channels=channels,
            package_template=package_template,
            dedupe_key=dedupe_key,
        )

    def _resolve_channels(self, rule: PushRule) -> list[ResolvedChannelSpec]:
        channels: list[ResolvedChannelSpec] = []
        seen: set[tuple[str, str, str | None]] = set()
        for channel_spec in rule.delivery_channels or []:
            resolved = ChannelRegistry.resolve_spec(channel_spec)
            key = (resolved.channel_type, resolved.destination, resolved.target_language)
            if key not in seen:
                channels.append(resolved)
                seen.add(key)

        for audience_id in rule.audiences or []:
            audience = self.session.get(Audience, audience_id)
            if not audience or not audience.enabled:
                continue
            for channel_spec in audience.delivery_channels or []:
                resolved = ChannelRegistry.resolve_spec(channel_spec)
                key = (resolved.channel_type, resolved.destination, resolved.target_language)
                if key not in seen:
                    channels.append(resolved)
                    seen.add(key)
        return channels


def _validated_choice(value: object, allowed: set[str], label: str) -> str:
    if not isinstance(value, str) or value not in allowed:
        raise ValueError(f"Invalid {label}: {value!r}")
    return value


def _priority(value: str) -> PushPriority:
    if value in VALID_PRIORITIES:
        return value  # type: ignore[return-value]
    return "normal"


def _table(value: object, label: str) -> dict[str, object]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be a table")
    return value


def _string_list(value: object, label: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(item, str) and item for item in value):
        raise ValueError(f"{label} must be a list of strings")
    return value


def _suppression_table(spec: dict[str, Any]) -> dict[str, object]:
    suppression = dict(_table(spec.get("suppression", {}), "push rule suppression"))
    if "dedupe_key" in spec:
        suppression["dedupe_key"] = spec["dedupe_key"]
    if "cooldown_minutes" in spec:
        suppression["cooldown_minutes"] = spec["cooldown_minutes"]

    dedupe_key = suppression.get("dedupe_key")
    if dedupe_key is not None and dedupe_key not in VALID_DEDUPE_KEYS:
        raise ValueError(f"Invalid push rule dedupe_key: {dedupe_key!r}")

    cooldown = suppression.get("cooldown_minutes")
    if cooldown is not None:
        if isinstance(cooldown, bool) or not isinstance(cooldown, int | float) or cooldown < 0:
            raise ValueError("push rule cooldown_minutes must be a non-negative number")
    return suppression


def _action_for(rule: PushRule) -> PushAction:
    if rule.priority == "emergency":
        return "escalate"
    if rule.mode == "immediate":
        return "push_now"
    if rule.mode == "digest":
        return "queue_digest"
    if (rule.monitor or {}).get("queue_for_digest"):
        return "queue_digest"
    return "monitor_only"


def _default_template(action: PushAction) -> str:
    if action == "escalate":
        return "emergency_card"
    if action == "push_now":
        return "breaking_card"
    if action == "queue_digest":
        return "ranked_brief"
    return "monitor_record"
