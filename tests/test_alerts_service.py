"""Tests for AlertRuleEngine."""

from datetime import UTC, datetime, timedelta

from sqlalchemy.orm import Session

from news_pulse.alerts.service import AlertRuleEngine
from news_pulse.db.models import Alert, AlertRule, Cluster, OSINTScore, Source, TrendSnapshot


def _source() -> Source:
    return Source(
        name="Test Source",
        platform="rss",
        source_type="news-org",
        confidence=75,
    )


def _cluster(db_session: Session, **kwargs) -> Cluster:
    from datetime import datetime
    now = datetime.now()

    source = _source()
    db_session.add(source)
    db_session.commit()

    cluster = Cluster(
        title=kwargs.get("title", "Test Cluster"),
        summary=kwargs.get("summary", "Test summary"),
        topics=kwargs.get("topics", ["politics"]),
        severity=kwargs.get("severity", "medium"),
        confidence=kwargs.get("confidence", 0.7),
        region=kwargs.get("region", "us"),
        source_count=1,
        source_diversity=1,
        first_seen_at=now,
        latest_seen_at=now,
    )
    db_session.add(cluster)
    db_session.commit()
    return cluster


def _alert_rule(db_session: Session, **kwargs) -> AlertRule:
    rule = AlertRule(
        name=kwargs.get("name", "Test Rule"),
        enabled=kwargs.get("enabled", True),
        conditions=kwargs.get("conditions", {}),
        suppression_window_minutes=kwargs.get("suppression_window_minutes", 0),
    )
    db_session.add(rule)
    db_session.commit()
    return rule


def test_evaluate_cluster_no_rules(db_session: Session) -> None:
    cluster = _cluster(db_session)
    engine = AlertRuleEngine(db_session)

    alert_ids = engine.evaluate_cluster(cluster.id)
    assert alert_ids == []


def test_evaluate_cluster_matching_topics(db_session: Session) -> None:
    cluster = _cluster(db_session, topics=["politics", "election"])

    _alert_rule(
        db_session,
        conditions={"topics": ["politics"]},
    )

    engine = AlertRuleEngine(db_session)
    alert_ids = engine.evaluate_cluster(cluster.id)

    assert len(alert_ids) == 1
    alert = db_session.get(Alert, alert_ids[0])
    assert alert is not None
    assert cluster.title in alert.title


def test_evaluate_cluster_no_matching_topics(db_session: Session) -> None:
    cluster = _cluster(db_session, topics=["sports"])

    _alert_rule(
        db_session,
        conditions={"topics": ["politics"]},
    )

    engine = AlertRuleEngine(db_session)
    alert_ids = engine.evaluate_cluster(cluster.id)

    assert alert_ids == []


def test_evaluate_cluster_with_osint_score(db_session: Session) -> None:
    cluster = _cluster(db_session)

    score = OSINTScore(
        target_type="cluster",
        target_id=cluster.id,
        final_score=85.0,
    )
    db_session.add(score)
    db_session.commit()

    _alert_rule(
        db_session,
        conditions={"min_osint_quality": 80},
    )

    engine = AlertRuleEngine(db_session)
    alert_ids = engine.evaluate_cluster(cluster.id)

    assert len(alert_ids) == 1


def test_evaluate_cluster_below_osint_threshold(db_session: Session) -> None:
    cluster = _cluster(db_session)

    score = OSINTScore(
        target_type="cluster",
        target_id=cluster.id,
        final_score=50.0,
    )
    db_session.add(score)
    db_session.commit()

    _alert_rule(
        db_session,
        conditions={"min_osint_quality": 80},
    )

    engine = AlertRuleEngine(db_session)
    alert_ids = engine.evaluate_cluster(cluster.id)

    assert alert_ids == []


def test_evaluate_cluster_uses_latest_osint_score(db_session: Session) -> None:
    cluster = _cluster(db_session)
    now = datetime.now(UTC)

    old_score = OSINTScore(
        target_type="cluster",
        target_id=cluster.id,
        final_score=0.05,
        created_at=now - timedelta(minutes=5),
    )
    latest_score = OSINTScore(
        target_type="cluster",
        target_id=cluster.id,
        final_score=0.85,
        created_at=now,
    )
    db_session.add_all([old_score, latest_score])
    db_session.commit()

    _alert_rule(
        db_session,
        conditions={"min_osint_quality": 0.8},
    )

    engine = AlertRuleEngine(db_session)
    alert_ids = engine.evaluate_cluster(cluster.id)

    assert len(alert_ids) == 1
    alert = db_session.get(Alert, alert_ids[0])
    assert alert is not None
    assert alert.osint_quality_score == latest_score.final_score


def test_evaluate_cluster_multiple_rules(db_session: Session) -> None:
    cluster = _cluster(db_session, topics=["politics"])

    _alert_rule(db_session, name="Rule1", conditions={"topics": ["politics"]})
    _alert_rule(db_session, name="Rule2", conditions={"topics": ["security"]})

    engine = AlertRuleEngine(db_session)
    alert_ids = engine.evaluate_cluster(cluster.id)

    assert len(alert_ids) == 1


def test_evaluate_trend_matching(db_session: Session) -> None:
    snapshot = TrendSnapshot(
        scope="region",
        key="us",
        count=50,
        baseline=10,
        multiplier=5.0,
        level="high",
        window_minutes=15,
    )
    db_session.add(snapshot)
    db_session.commit()

    _alert_rule(
        db_session,
        conditions={"scope": "region", "key": "us", "min_multiplier": 3.0},
    )

    engine = AlertRuleEngine(db_session)
    alert_ids = engine.evaluate_trend(snapshot.id)

    assert len(alert_ids) == 1
    alert = db_session.get(Alert, alert_ids[0])
    assert "us" in alert.title
    assert alert.severity == "medium"


def test_evaluate_trend_no_match_scope(db_session: Session) -> None:
    snapshot = TrendSnapshot(
        scope="region",
        key="eu",
        count=50,
        baseline=10,
        multiplier=5.0,
        level="high",
        window_minutes=15,
    )
    db_session.add(snapshot)
    db_session.commit()

    _alert_rule(
        db_session,
        conditions={"scope": "region", "key": "us", "min_multiplier": 3.0},
    )

    engine = AlertRuleEngine(db_session)
    alert_ids = engine.evaluate_trend(snapshot.id)

    assert alert_ids == []


def test_evaluate_trend_no_match_multiplier(db_session: Session) -> None:
    snapshot = TrendSnapshot(
        scope="region",
        key="us",
        count=20,
        baseline=10,
        multiplier=2.0,
        level="low",
        window_minutes=15,
    )
    db_session.add(snapshot)
    db_session.commit()

    _alert_rule(
        db_session,
        conditions={"scope": "region", "key": "us", "min_multiplier": 3.0},
    )

    engine = AlertRuleEngine(db_session)
    alert_ids = engine.evaluate_trend(snapshot.id)

    assert alert_ids == []


def test_evaluate_trend_skips_cluster_only_topic_rule(db_session: Session) -> None:
    snapshot = TrendSnapshot(
        scope="region",
        key="us",
        count=50,
        baseline=10,
        multiplier=5.0,
        level="high",
        window_minutes=15,
    )
    db_session.add(snapshot)
    db_session.commit()

    _alert_rule(
        db_session,
        conditions={"topics": ["security"], "min_osint_quality": 0.7},
    )

    engine = AlertRuleEngine(db_session)
    alert_ids = engine.evaluate_trend(snapshot.id)

    assert alert_ids == []


def test_suppress_duplicate_alerts_no_suppression(db_session: Session) -> None:
    cluster = _cluster(db_session)
    rule = _alert_rule(db_session, suppression_window_minutes=0)

    alert = Alert(
        cluster_id=cluster.id,
        title="Test Alert",
        summary="Test",
        severity="medium",
        confidence=0.8,
        matched_rule_ids=[rule.id],
    )
    db_session.add(alert)
    db_session.commit()

    engine = AlertRuleEngine(db_session)
    result = engine.suppress_duplicate_alerts([alert.id])

    assert alert.id in result


def test_suppress_duplicate_alerts_with_suppression_window(db_session: Session) -> None:
    cluster = _cluster(db_session)
    rule = _alert_rule(db_session, suppression_window_minutes=60)

    old_alert = Alert(
        cluster_id=cluster.id,
        title="Test Alert",
        summary="Test",
        severity="medium",
        confidence=0.8,
        created_at=datetime.now(UTC) - timedelta(minutes=30),
        matched_rule_ids=[rule.id],
    )
    db_session.add(old_alert)
    db_session.commit()

    new_alert = Alert(
        cluster_id=cluster.id,
        title="Test Alert",
        summary="Test",
        severity="medium",
        confidence=0.8,
        matched_rule_ids=[rule.id],
    )
    db_session.add(new_alert)
    db_session.commit()

    engine = AlertRuleEngine(db_session)
    result = engine.suppress_duplicate_alerts([new_alert.id])

    assert new_alert.id not in result


def test_suppress_duplicate_alerts_ignores_different_rule(db_session: Session) -> None:
    cluster = _cluster(db_session)
    matching_rule = _alert_rule(db_session, rule_id="matching-rule", suppression_window_minutes=60)
    other_rule = _alert_rule(db_session, rule_id="other-rule", suppression_window_minutes=60)

    old_alert = Alert(
        cluster_id=cluster.id,
        title="Test Alert",
        summary="Test",
        severity="medium",
        confidence=0.8,
        created_at=datetime.now(UTC) - timedelta(minutes=30),
        matched_rule_ids=[other_rule.id],
    )
    db_session.add(old_alert)
    db_session.commit()

    new_alert = Alert(
        cluster_id=cluster.id,
        title="Test Alert",
        summary="Test",
        severity="medium",
        confidence=0.8,
        matched_rule_ids=[matching_rule.id],
    )
    db_session.add(new_alert)
    db_session.commit()

    engine = AlertRuleEngine(db_session)
    result = engine.suppress_duplicate_alerts([new_alert.id])

    assert new_alert.id in result


def test_suppress_duplicate_alerts_outside_window(db_session: Session) -> None:
    cluster = _cluster(db_session)
    rule = _alert_rule(db_session, suppression_window_minutes=60)

    old_alert = Alert(
        cluster_id=cluster.id,
        title="Test Alert",
        summary="Test",
        severity="medium",
        confidence=0.8,
        created_at=datetime.now(UTC) - timedelta(hours=2),
        matched_rule_ids=[rule.id],
    )
    db_session.add(old_alert)
    db_session.commit()

    new_alert = Alert(
        cluster_id=cluster.id,
        title="Test Alert",
        summary="Test",
        severity="medium",
        confidence=0.8,
        matched_rule_ids=[rule.id],
    )
    db_session.add(new_alert)
    db_session.commit()

    engine = AlertRuleEngine(db_session)
    result = engine.suppress_duplicate_alerts([new_alert.id])

    assert new_alert.id in result


def test_sync_rules_accepts_explicit_delivery_channel_spec(db_session: Session) -> None:
    spec = {
        "id": "wecom-rule",
        "name": "WeCom Rule",
        "enabled": True,
        "conditions": {"topics": ["security"]},
        "delivery_channels": [
            {
                "type": "wecom",
                "destination": (
                    "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=test-key"
                ),
            }
        ],
    }

    added, updated = AlertRuleEngine(db_session).sync_rules([spec])

    assert (added, updated) == (1, 0)
    rule = db_session.get(AlertRule, "wecom-rule")
    assert rule is not None
    assert rule.delivery_channels == spec["delivery_channels"]


def test_sync_rules_rejects_invalid_delivery_channel_spec(db_session: Session) -> None:
    import pytest

    spec = {
        "id": "bad-rule",
        "name": "Bad Rule",
        "conditions": {"topics": ["security"]},
        "delivery_channels": [
            {"type": "pagerduty", "destination": "https://example.test/hook"}
        ],
    }

    with pytest.raises(ValueError, match="Unknown channel"):
        AlertRuleEngine(db_session).sync_rules([spec])
