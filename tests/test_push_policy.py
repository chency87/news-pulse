"""Tests for push policy matching and validation."""

import pytest
from sqlalchemy.orm import Session

from news_pulse.db.models import Audience, PushDecisionRecord, PushRule
from news_pulse.push_policy.matcher import phrase_in_text
from news_pulse.push_policy.models import CandidateContext
from news_pulse.push_policy.service import PushPolicyEngine


def test_phrase_matching_normalizes_case_and_punctuation() -> None:
    assert phrase_in_text("Red Sea", "Shipping delays in the red-sea corridor")
    assert not phrase_in_text("AI Act", "The chair said act quickly")


def test_sync_push_policy_rules_with_audience(db_session: Session) -> None:
    audience_spec = {
        "id": "security-team",
        "name": "Security Team",
        "quiet_hours": {"start": "22:00", "end": "07:00", "timezone": "UTC"},
        "delivery_channels": [
            {
                "type": "wecom",
                "destination": "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=test",
            }
        ],
    }
    push_spec = {
        "id": "breaking-security",
        "name": "Breaking Security",
        "enabled": True,
        "mode": "immediate",
        "priority": "breaking",
        "dedupe_key": "cluster",
        "cooldown_minutes": 20,
        "audiences": ["security-team"],
        "match": {
            "fields": ["conflict_security"],
            "topics": ["security"],
            "min_confidence": 0.65,
        },
        "package": {"template": "breaking_card"},
    }

    result = PushPolicyEngine(db_session).sync([push_spec], [audience_spec])

    assert result == (1, 0, 1, 0)
    audience = db_session.get(Audience, "security-team")
    rule = db_session.get(PushRule, "breaking-security")
    assert audience is not None
    assert rule is not None
    assert rule.suppression["dedupe_key"] == "cluster"
    assert rule.audiences == ["security-team"]


def test_evaluate_breaking_rule_inherits_audience_channels(db_session: Session) -> None:
    engine = PushPolicyEngine(db_session)
    engine.sync(
        [
            {
                "id": "breaking-security",
                "name": "Breaking Security",
                "mode": "immediate",
                "priority": "breaking",
                "audiences": ["security-team"],
                "match": {
                    "fields": ["conflict_security"],
                    "topics": ["security"],
                    "min_confidence": 0.65,
                    "min_velocity": 1.5,
                },
                "package": {"template": "breaking_card"},
            }
        ],
        [
            {
                "id": "security-team",
                "name": "Security Team",
                "delivery_channels": [
                    {
                        "type": "wecom",
                        "destination": "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=test",
                    }
                ],
            }
        ],
    )
    candidate = CandidateContext(
        candidate_type="cluster",
        candidate_id="cluster-1",
        title="Security incident reported",
        fields=["conflict_security"],
        topics=["security"],
        confidence=0.8,
        velocity=2.0,
    )

    decisions = engine.evaluate(candidate)

    assert len(decisions) == 1
    decision = decisions[0]
    assert decision.action == "push_now"
    assert decision.priority == "breaking"
    assert decision.package_template == "breaking_card"
    assert decision.channels[0].channel_type == "wecom"
    assert db_session.query(PushDecisionRecord).count() == 0


def test_record_decisions_persists_explicit_push_ledger(db_session: Session) -> None:
    engine = PushPolicyEngine(db_session)
    engine.sync_rules(
        [
            {
                "id": "breaking-security",
                "name": "Breaking Security",
                "mode": "immediate",
                "priority": "breaking",
                "delivery_channels": [
                    {
                        "type": "webhook",
                        "destination": "https://example.test/webhook",
                    }
                ],
            }
        ]
    )
    decisions = engine.evaluate(
        CandidateContext(
            candidate_type="article",
            candidate_id="article-1",
            title="Security incident",
        )
    )

    record_ids = engine.record_decisions(decisions, metadata={"source": "test"})

    assert len(record_ids) == 1
    record = db_session.get(PushDecisionRecord, record_ids[0])
    assert record is not None
    assert record.candidate_type == "article"
    assert record.action == "push_now"
    assert record.channels[0]["type"] == "webhook"


def test_evaluate_emergency_rule_escalates(db_session: Session) -> None:
    engine = PushPolicyEngine(db_session)
    engine.sync_rules(
        [
            {
                "id": "emergency-critical",
                "name": "Emergency Critical",
                "mode": "immediate",
                "priority": "emergency",
                "match": {
                    "severities": ["critical"],
                    "keywords_any": ["evacuation"],
                    "min_confidence": 0.7,
                },
            }
        ]
    )
    candidate = CandidateContext(
        candidate_type="cluster",
        candidate_id="cluster-2",
        title="Evacuation ordered after critical incident",
        severity="critical",
        confidence=0.9,
    )

    decisions = engine.evaluate(candidate)

    assert len(decisions) == 1
    assert decisions[0].action == "escalate"
    assert decisions[0].package_template == "emergency_card"


def test_monitor_rule_can_queue_for_digest(db_session: Session) -> None:
    engine = PushPolicyEngine(db_session)
    engine.sync_rules(
        [
            {
                "id": "monitor-ai-regulation",
                "name": "Monitor AI Regulation",
                "mode": "monitor",
                "priority": "normal",
                "match": {
                    "fields": ["policy_regulation"],
                    "keywords_any": ["AI Act"],
                    "entities_any": ["European Commission"],
                },
                "monitor": {
                    "queue_for_digest": True,
                    "digest_rule_ids": ["daily-policy-digest"],
                },
            }
        ]
    )
    candidate = CandidateContext(
        candidate_type="article",
        candidate_id="article-1",
        title="European Commission discusses AI Act enforcement",
        fields=["policy_regulation"],
        entities=["European Commission"],
    )

    decisions = engine.evaluate(candidate)

    assert len(decisions) == 1
    assert decisions[0].action == "queue_digest"
    assert decisions[0].package_template == "ranked_brief"


def test_push_rule_does_not_match_missing_threshold(db_session: Session) -> None:
    engine = PushPolicyEngine(db_session)
    engine.sync_rules(
        [
            {
                "id": "fast-security",
                "name": "Fast Security",
                "mode": "immediate",
                "priority": "breaking",
                "match": {"topics": ["security"], "min_velocity": 2.0},
            }
        ]
    )

    decisions = engine.evaluate(
        CandidateContext(
            candidate_type="cluster",
            candidate_id="cluster-3",
            topics=["security"],
            velocity=1.0,
        )
    )

    assert decisions == []


def test_sync_rejects_unknown_audience(db_session: Session) -> None:
    with pytest.raises(ValueError, match="Unknown push rule audiences"):
        PushPolicyEngine(db_session).sync_rules(
            [
                {
                    "id": "bad-rule",
                    "name": "Bad Rule",
                    "audiences": ["missing-team"],
                }
            ]
        )


def test_sync_rejects_invalid_push_mode(db_session: Session) -> None:
    with pytest.raises(ValueError, match="Invalid push rule mode"):
        PushPolicyEngine(db_session).sync_rules(
            [
                {
                    "id": "bad-rule",
                    "name": "Bad Rule",
                    "mode": "broadcast",
                }
            ]
        )
