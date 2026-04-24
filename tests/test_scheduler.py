"""Tests for the scheduler module."""

from datetime import datetime

import pytest

from news_pulse.db.models import FetchTier
from news_pulse.scheduler.timeline import (
    ALWAYS_ON_TEMPLATE,
    CRISIS_MODE_TEMPLATE,
    OFFICE_HOURS_TEMPLATE,
    SchedulePeriod,
    ScheduleTemplate,
    TimelineScheduler,
    get_scheduler,
)


class TestTimelineScheduler:
    def test_resolve_morning_period(self) -> None:
        scheduler = TimelineScheduler(ALWAYS_ON_TEMPLATE)
        result = scheduler.resolve(datetime(2024, 6, 15, 9, 0))
        assert result.period_key == "morning"
        assert result.collect is True
        assert result.enrich is True
        assert result.report_mode == "incremental"

    def test_resolve_afternoon_period(self) -> None:
        scheduler = TimelineScheduler(ALWAYS_ON_TEMPLATE)
        result = scheduler.resolve(datetime(2024, 6, 15, 14, 0))
        assert result.period_key == "afternoon"
        assert result.analyze is True

    def test_resolve_evening_period(self) -> None:
        scheduler = TimelineScheduler(ALWAYS_ON_TEMPLATE)
        result = scheduler.resolve(datetime(2024, 6, 15, 19, 0))
        assert result.period_key == "evening"
        assert result.push is True

    def test_resolve_night_period(self) -> None:
        scheduler = TimelineScheduler(ALWAYS_ON_TEMPLATE)
        result = scheduler.resolve(datetime(2024, 6, 15, 23, 0))
        assert result.period_key == "night"
        assert result.enrich is False
        assert result.analyze is False
        assert result.push is False
        assert result.tier_fetch_multipliers.get("T3") == 0.0

    def test_resolve_crossover_midnight(self) -> None:
        scheduler = TimelineScheduler(ALWAYS_ON_TEMPLATE)
        result = scheduler.resolve(datetime(2024, 6, 15, 0, 0))
        assert result.period_key == "night"

    def test_office_hours_business_hours(self) -> None:
        scheduler = TimelineScheduler(OFFICE_HOURS_TEMPLATE)
        result = scheduler.resolve(datetime(2024, 6, 15, 10, 0))
        assert result.period_key == "business-hours"
        assert result.push is True

    def test_office_hours_off_hours(self) -> None:
        scheduler = TimelineScheduler(OFFICE_HOURS_TEMPLATE)
        result = scheduler.resolve(datetime(2024, 6, 15, 2, 0))
        assert result.period_key == "off-hours"
        assert result.collect is False

    def test_crisis_mode_always_active(self) -> None:
        scheduler = TimelineScheduler(CRISIS_MODE_TEMPLATE)
        result = scheduler.resolve(datetime(2024, 6, 15, 3, 0))
        assert result.period_key == "continuous"
        assert result.collect is True
        assert result.tier_fetch_multipliers.get("T1") == 2.0

    def test_once_per_period_key(self) -> None:
        scheduler = TimelineScheduler(ALWAYS_ON_TEMPLATE)
        result = scheduler.resolve(datetime(2024, 6, 15, 9, 0))
        assert len(result.once_keys) == 1
        assert "always-on:morning:2024-06-15" in result.once_keys[0]

    def test_once_key_unique_per_day(self) -> None:
        scheduler = TimelineScheduler(ALWAYS_ON_TEMPLATE)
        key1 = scheduler.resolve(datetime(2024, 6, 15, 9, 0)).once_keys[0]
        key2 = scheduler.resolve(datetime(2024, 6, 16, 9, 0)).once_keys[0]
        assert key1 != key2

    def test_filter_active_tiers(self) -> None:
        scheduler = TimelineScheduler(ALWAYS_ON_TEMPLATE, active_tiers=[FetchTier.T1, FetchTier.T2])
        result = scheduler.resolve(datetime(2024, 6, 15, 9, 0))
        assert "T1" in result.tier_fetch_multipliers
        assert "T2" in result.tier_fetch_multipliers
        assert "T3" not in result.tier_fetch_multipliers

    def test_get_period_for_hour(self) -> None:
        scheduler = TimelineScheduler(ALWAYS_ON_TEMPLATE)
        period = scheduler.get_period_for_hour(9)
        assert period is not None
        assert period.name == "morning"

    def test_get_report_mode_for_hour(self) -> None:
        scheduler = TimelineScheduler(CRISIS_MODE_TEMPLATE)
        mode = scheduler.get_report_mode_for_hour(12)
        assert mode == "incremental"


class TestOverlapDetection:
    def test_no_overlap_in_standard_templates(self) -> None:
        for template in [ALWAYS_ON_TEMPLATE, OFFICE_HOURS_TEMPLATE, CRISIS_MODE_TEMPLATE]:
            scheduler = TimelineScheduler(template)
            overlaps = scheduler._detect_overlaps()
            assert len(overlaps) == 0, f"Template {template.name} has overlaps"

    def test_overlap_detection(self) -> None:
        overlapping_template = ScheduleTemplate(
            name="test",
            periods=[
                SchedulePeriod(name="a", start_hour=8, end_hour=12),
                SchedulePeriod(name="b", start_hour=10, end_hour=14),
            ],
        )
        scheduler = TimelineScheduler(overlapping_template)
        overlaps = scheduler._detect_overlaps()
        assert len(overlaps) == 1
        assert overlaps[0].hour == 10
        assert overlaps[0].period_a == "a"
        assert overlaps[0].period_b == "b"

    def test_raises_on_overlap_in_resolve(self) -> None:
        overlapping_template = ScheduleTemplate(
            name="test",
            periods=[
                SchedulePeriod(name="a", start_hour=8, end_hour=12),
                SchedulePeriod(name="b", start_hour=10, end_hour=14),
            ],
        )
        scheduler = TimelineScheduler(overlapping_template)
        with pytest.raises(ValueError, match="overlapping periods"):
            scheduler.resolve(datetime(2024, 6, 15, 11, 0))


class TestGetScheduler:
    def test_get_scheduler_by_name(self) -> None:
        scheduler = get_scheduler("always-on")
        assert scheduler.template.name == "always-on"

    def test_get_scheduler_invalid_name(self) -> None:
        with pytest.raises(ValueError, match="Unknown template"):
            get_scheduler("nonexistent")

    def test_get_scheduler_with_tiers(self) -> None:
        scheduler = get_scheduler("always-on", active_tiers=[FetchTier.T1])
        result = scheduler.resolve(datetime(2024, 6, 15, 9, 0))
        assert list(result.tier_fetch_multipliers.keys()) == ["T1"]
