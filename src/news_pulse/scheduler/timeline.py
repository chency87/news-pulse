"""TrendRadar-style scheduling contracts."""

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

from news_pulse.db.models import FetchTier


class PeriodType(StrEnum):
    MORNING = "morning"
    AFTERNOON = "afternoon"
    EVENING = "evening"
    NIGHT = "night"


@dataclass(frozen=True)
class SchedulePeriod:
    name: str
    start_hour: int
    end_hour: int
    collect: bool = True
    enrich: bool = True
    analyze: bool = True
    alert: bool = True
    push: bool = True
    report_mode: str = "incremental"
    tier_fetch_multipliers: dict[str, float] = field(
        default_factory=lambda: {
            "T1": 1.0,
            "T2": 0.5,
            "T3": 0.25,
        }
    )


@dataclass(frozen=True)
class ScheduleTemplate:
    name: str
    periods: list[SchedulePeriod]


@dataclass(frozen=True)
class ResolvedSchedule:
    """Actions the system should perform at a specific time."""

    period_key: str | None
    collect: bool
    enrich: bool
    analyze: bool
    alert: bool
    push: bool
    report_mode: str
    once_keys: list[str]
    tier_fetch_multipliers: dict[str, float]


@dataclass
class OverlapError:
    """Details of a scheduling overlap conflict."""

    period_a: str
    period_b: str
    hour: int


ALWAYS_ON_TEMPLATE = ScheduleTemplate(
    name="always-on",
    periods=[
        SchedulePeriod(
            name="morning",
            start_hour=6,
            end_hour=12,
            collect=True,
            enrich=True,
            analyze=True,
            alert=True,
            push=True,
            report_mode="incremental",
        ),
        SchedulePeriod(
            name="afternoon",
            start_hour=12,
            end_hour=18,
            collect=True,
            enrich=True,
            analyze=True,
            alert=True,
            push=True,
            report_mode="incremental",
        ),
        SchedulePeriod(
            name="evening",
            start_hour=18,
            end_hour=22,
            collect=True,
            enrich=True,
            analyze=True,
            alert=True,
            push=True,
            report_mode="incremental",
        ),
        SchedulePeriod(
            name="night",
            start_hour=22,
            end_hour=6,
            collect=True,
            enrich=False,
            analyze=False,
            alert=True,
            push=False,
            report_mode="incremental",
            tier_fetch_multipliers={"T1": 1.0, "T2": 0.25, "T3": 0.0},
        ),
    ],
)

OFFICE_HOURS_TEMPLATE = ScheduleTemplate(
    name="office-hours",
    periods=[
        SchedulePeriod(
            name="morning",
            start_hour=6,
            end_hour=9,
            collect=True,
            enrich=True,
            analyze=True,
            alert=True,
            push=False,
            report_mode="incremental",
        ),
        SchedulePeriod(
            name="business-hours",
            start_hour=9,
            end_hour=17,
            collect=True,
            enrich=True,
            analyze=True,
            alert=True,
            push=True,
            report_mode="incremental",
        ),
        SchedulePeriod(
            name="evening",
            start_hour=17,
            end_hour=22,
            collect=True,
            enrich=True,
            analyze=True,
            alert=True,
            push=False,
            report_mode="incremental",
        ),
        SchedulePeriod(
            name="off-hours",
            start_hour=22,
            end_hour=6,
            collect=False,
            enrich=False,
            analyze=False,
            alert=True,
            push=False,
            report_mode="incremental",
            tier_fetch_multipliers={"T1": 0.5, "T2": 0.0, "T3": 0.0},
        ),
    ],
)

CRISIS_MODE_TEMPLATE = ScheduleTemplate(
    name="crisis-mode",
    periods=[
        SchedulePeriod(
            name="continuous",
            start_hour=0,
            end_hour=24,
            collect=True,
            enrich=True,
            analyze=True,
            alert=True,
            push=True,
            report_mode="incremental",
            tier_fetch_multipliers={"T1": 2.0, "T2": 1.5, "T3": 1.0},
        ),
    ],
)

MORNING_DIGEST_TEMPLATE = ScheduleTemplate(
    name="morning-evening",
    periods=[
        SchedulePeriod(
            name="morning",
            start_hour=6,
            end_hour=10,
            collect=True,
            enrich=True,
            analyze=True,
            alert=True,
            push=True,
            report_mode="daily",
        ),
        SchedulePeriod(
            name="evening",
            start_hour=18,
            end_hour=22,
            collect=True,
            enrich=True,
            analyze=True,
            alert=True,
            push=True,
            report_mode="daily",
        ),
        SchedulePeriod(
            name="quiet",
            start_hour=22,
            end_hour=6,
            collect=False,
            enrich=False,
            analyze=False,
            alert=False,
            push=False,
            report_mode="incremental",
            tier_fetch_multipliers={"T1": 0.0, "T2": 0.0, "T3": 0.0},
        ),
    ],
)

NAMED_TEMPLATES: dict[str, ScheduleTemplate] = {
    "always-on": ALWAYS_ON_TEMPLATE,
    "office-hours": OFFICE_HOURS_TEMPLATE,
    "crisis-mode": CRISIS_MODE_TEMPLATE,
    "morning-evening": MORNING_DIGEST_TEMPLATE,
}


class TimelineScheduler:
    """Resolve schedule configuration into executable actions."""

    def __init__(
        self,
        template: ScheduleTemplate | None = None,
        active_tiers: list[FetchTier] | None = None,
    ) -> None:
        self.template = template or ALWAYS_ON_TEMPLATE
        self.active_tiers = active_tiers or [FetchTier.T1, FetchTier.T2, FetchTier.T3]

    def resolve(self, now: datetime | None = None) -> ResolvedSchedule:
        """Resolve current schedule.

        Args:
            now: The datetime to resolve for. Defaults to current UTC time.

        Returns:
            ResolvedSchedule with action flags and once-per-period keys.

        Raises:
            OverlapError: If overlapping periods are detected and strict mode is enabled.
        """
        if now is None:
            from datetime import UTC

            now = datetime.now(UTC)
        current_hour = now.hour

        overlaps = self._detect_overlaps()
        if overlaps:
            raise ValueError(f"Schedule template has overlapping periods: {overlaps}")

        matching_periods = self._find_matching_periods(current_hour)
        if not matching_periods:
            return self._idle_schedule()

        if len(matching_periods) > 1:
            combined = self._merge_periods(matching_periods, current_hour)
            once_key = self._make_once_key(combined, now)
            return ResolvedSchedule(
                period_key=combined.name,
                collect=combined.collect,
                enrich=combined.enrich,
                analyze=combined.analyze,
                alert=combined.alert,
                push=combined.push,
                report_mode=combined.report_mode,
                once_keys=[once_key],
                tier_fetch_multipliers=self._filter_tiers(combined.tier_fetch_multipliers),
            )

        period = matching_periods[0]
        once_key = self._make_once_key(period, now)
        return ResolvedSchedule(
            period_key=period.name,
            collect=period.collect,
            enrich=period.enrich,
            analyze=period.analyze,
            alert=period.alert,
            push=period.push,
            report_mode=period.report_mode,
            once_keys=[once_key],
            tier_fetch_multipliers=self._filter_tiers(period.tier_fetch_multipliers),
        )

    def _find_matching_periods(self, hour: int) -> list[SchedulePeriod]:
        matching: list[SchedulePeriod] = []
        for period in self.template.periods:
            if self._hour_in_period(hour, period):
                matching.append(period)
        return matching

    def _hour_in_period(self, hour: int, period: SchedulePeriod) -> bool:
        if period.start_hour <= period.end_hour:
            return period.start_hour <= hour < period.end_hour
        return hour >= period.start_hour or hour < period.end_hour

    def _detect_overlaps(self) -> list[OverlapError]:
        """Detect overlapping periods in the schedule template."""
        overlaps: list[OverlapError] = []
        periods = self.template.periods

        for i, period_a in enumerate(periods):
            for period_b in periods[i + 1 :]:
                overlap = self._check_period_overlap(period_a, period_b)
                if overlap:
                    overlaps.append(
                        OverlapError(
                            period_a=period_a.name,
                            period_b=period_b.name,
                            hour=overlap,
                        )
                    )
        return overlaps

    def _check_period_overlap(
        self, period_a: SchedulePeriod, period_b: SchedulePeriod
    ) -> int | None:
        for hour in range(24):
            in_a = self._hour_in_period(hour, period_a)
            in_b = self._hour_in_period(hour, period_b)
            if in_a and in_b:
                return hour
        return None

    def _merge_periods(self, periods: list[SchedulePeriod], current_hour: int) -> SchedulePeriod:
        """Merge overlapping periods, preferring the one covering current hour."""
        primary = next(p for p in periods if self._hour_in_period(current_hour, p))
        fallback = periods[0] if primary is periods[0] else periods[-1]

        return SchedulePeriod(
            name=f"{primary.name}+{fallback.name}" if primary != fallback else primary.name,
            start_hour=min(p.start_hour for p in periods),
            end_hour=max(p.end_hour for p in periods),
            collect=any(p.collect for p in periods),
            enrich=any(p.enrich for p in periods),
            analyze=any(p.analyze for p in periods),
            alert=all(p.alert for p in periods),
            push=any(p.push for p in periods),
            report_mode=primary.report_mode,
            tier_fetch_multipliers=primary.tier_fetch_multipliers,
        )

    def _make_once_key(self, period: SchedulePeriod, now: datetime) -> str:
        """Generate a key that is unique per period per day (for once-per-period actions)."""
        day_key = now.strftime("%Y-%m-%d")
        return f"{self.template.name}:{period.name}:{day_key}"

    def _filter_tiers(self, multipliers: dict[str, float]) -> dict[str, float]:
        """Filter tier multipliers to only include active tiers."""
        return {tier.value: multipliers.get(tier.value, 0.0) for tier in self.active_tiers}

    def _idle_schedule(self) -> ResolvedSchedule:
        """Return a schedule with all actions disabled."""
        return ResolvedSchedule(
            period_key=None,
            collect=False,
            enrich=False,
            analyze=False,
            alert=False,
            push=False,
            report_mode="incremental",
            once_keys=[],
            tier_fetch_multipliers={t.value: 0.0 for t in self.active_tiers},
        )

    def get_period_for_hour(self, hour: int) -> SchedulePeriod | None:
        """Get the period that covers a specific hour."""
        periods = self._find_matching_periods(hour)
        return periods[0] if periods else None

    def get_report_mode_for_hour(self, hour: int) -> str:
        """Get the report mode for a specific hour."""
        period = self.get_period_for_hour(hour)
        return period.report_mode if period else "incremental"


def get_scheduler(
    template_name: str = "always-on",
    active_tiers: list[FetchTier] | None = None,
) -> TimelineScheduler:
    """Factory to create a scheduler from a named template."""
    template = NAMED_TEMPLATES.get(template_name)
    if template is None:
        raise ValueError(
            f"Unknown template: {template_name}. Available: {list(NAMED_TEMPLATES.keys())}"
        )
    return TimelineScheduler(template=template, active_tiers=active_tiers)
