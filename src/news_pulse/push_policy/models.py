"""In-memory contracts for push policy evaluation."""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

from news_pulse.notifications.service import ResolvedChannelSpec

CandidateType = Literal["article", "cluster", "trend"]
PushAction = Literal["push_now", "queue_digest", "monitor_only", "suppress", "escalate"]
PushPriority = Literal["low", "normal", "breaking", "emergency"]


@dataclass(frozen=True)
class CandidateContext:
    """Normalized candidate data used by push policy rules."""

    candidate_type: CandidateType
    candidate_id: str
    title: str = ""
    summary: str = ""
    content: str = ""
    fields: list[str] = field(default_factory=list)
    topics: list[str] = field(default_factory=list)
    entities: list[str] = field(default_factory=list)
    regions: list[str] = field(default_factory=list)
    source_regions: list[str] = field(default_factory=list)
    source_types: list[str] = field(default_factory=list)
    source_tiers: list[str] = field(default_factory=list)
    source_ids: list[str] = field(default_factory=list)
    severity: str | None = None
    confidence: float | None = None
    osint_quality: float | None = None
    source_count: int | None = None
    source_diversity: int | None = None
    velocity: float | None = None
    trend_multiplier: float | None = None
    verification_status: str | None = None
    language: str | None = None
    created_at: datetime | None = None


@dataclass(frozen=True)
class PushDecision:
    """Policy decision produced for a matching candidate and push rule."""

    candidate_type: CandidateType
    candidate_id: str
    rule_id: str
    action: PushAction
    priority: PushPriority
    reason: str
    channels: list[ResolvedChannelSpec]
    package_template: str
    dedupe_key: str
    suppress_until: datetime | None = None
