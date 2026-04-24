"""OSINT quality scoring service contracts."""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Callable

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from news_pulse.db.models import Article, Cluster, OSINTScore, SourceType


@dataclass(frozen=True)
class ScoreBreakdown:
    score_id: str
    source_reliability: float
    content_quality: float
    corroboration: float
    freshness: float
    risk_penalty: float
    final_score: float
    confidence: float
    reasons: list[str] = field(default_factory=list)


class OSINTScoringService:
    """Compute explainable quality scores for sources, articles, and clusters."""

    def __init__(self, session_factory: Callable[[], Session] | Session) -> None:
        if isinstance(session_factory, Session):
            self.session_factory = lambda: session_factory
        else:
            self.session_factory = session_factory

    @classmethod
    def create(cls, session_factory: Callable[[], Session]) -> "OSINTScoringService":
        """Factory: create service."""
        return cls(session_factory=session_factory)

    def score_article(self, article_id: str) -> ScoreBreakdown:
        """Score a single article and persist OSINTScore."""
        with self.session_factory() as session:
            article = session.get(Article, article_id, options=[joinedload(Article.source)])
            if not article:
                raise ValueError(f"Article not found: {article_id}")
            source = article.source
            if not source:
                raise ValueError(f"Source not found for article: {article_id}")

            reasons = []

            # Source Reliability
            source_reliability = source.confidence / 100.0
            reasons.append(f"Source base confidence: {source.confidence}")
            if source.source_type == SourceType.OFFICIAL:
                source_reliability = min(1.0, source_reliability + 0.2)
                reasons.append("Bonus for official source")
            elif source.source_type == SourceType.NEWS_ORG:
                source_reliability = min(1.0, source_reliability + 0.1)
                reasons.append("Bonus for news organization")

            # Content Quality
            content_quality = 0.5
            if len(article.content) > 500:
                content_quality += 0.2
                reasons.append("Good content length")
            if article.authors:
                content_quality += 0.1
                reasons.append("Has author(s)")
            content_quality = min(1.0, content_quality)

            # Corroboration (low for a single article)
            corroboration = 0.1
            reasons.append("Single article corroboration is low by default")

            # Freshness
            freshness = 1.0
            if article.published_at:
                age_hours = (
                    datetime.now(UTC) - _as_aware_utc(article.published_at)
                ).total_seconds() / 3600
                if age_hours > 24:
                    freshness = max(0, 1.0 - (age_hours / 168.0))  # decay over a week
                    reasons.append(f"Article is {age_hours:.1f} hours old")

            # Risk Penalty
            risk_penalty = 0.0
            if source.source_type in [SourceType.BOT, SourceType.AGGREGATOR]:
                risk_penalty = 0.2
                reasons.append("Penalty for bot/aggregator source")

            # Final Score
            final_score = (
                (0.25 * source_reliability)
                + (0.25 * content_quality)
                + (0.30 * corroboration)
                + (0.15 * freshness)
                - (0.05 * risk_penalty)
            )
            final_score = max(0.0, min(1.0, final_score))

            score = OSINTScore(
                target_type="article",
                target_id=article.id,
                source_reliability=source_reliability,
                content_quality=content_quality,
                corroboration=corroboration,
                freshness=freshness,
                risk_penalty=risk_penalty,
                final_score=final_score,
                confidence=0.75,  # Baseline confidence for this model
                reasons=reasons,
                model_version="v1_initial",
            )
            session.add(score)
            session.commit()

            return ScoreBreakdown(
                score_id=score.id,
                source_reliability=source_reliability,
                content_quality=content_quality,
                corroboration=corroboration,
                freshness=freshness,
                risk_penalty=risk_penalty,
                final_score=final_score,
                confidence=score.confidence,
                reasons=reasons,
            )

    def score_cluster(self, cluster_id: str) -> ScoreBreakdown:
        """Score a cluster using corroboration and source diversity."""
        with self.session_factory() as session:
            cluster = session.get(Cluster, cluster_id)
            if not cluster:
                raise ValueError(f"Cluster not found: {cluster_id}")

            articles = (
                session.execute(
                    select(Article)
                    .where(Article.cluster_id == cluster.id)
                    .options(joinedload(Article.source))
                )
                .scalars()
                .all()
            )

            if not articles:
                raise ValueError(f"No articles found for cluster: {cluster_id}")

            reasons = []

            # Source Reliability
            source_confidences = [article.source.confidence for article in articles if article.source]
            avg_confidence = (
                sum(source_confidences) / len(source_confidences) if source_confidences else 0
            )
            source_reliability = avg_confidence / 100.0
            reasons.append(f"Average source confidence: {avg_confidence:.1f}")

            # Content Quality
            content_lengths = [len(article.content) for article in articles]
            avg_length = sum(content_lengths) / len(content_lengths) if content_lengths else 0
            content_quality = 0.5 + (0.2 if avg_length > 500 else 0)
            reasons.append(f"Average content length: {avg_length:.0f}")

            # Corroboration
            num_articles = len(articles)
            num_sources = len(set(article.source_id for article in articles))
            corroboration = min(1.0, (num_articles * 0.1) + (num_sources * 0.2))
            reasons.append(f"Corroborated by {num_articles} articles from {num_sources} sources")

            # Freshness
            freshness = 1.0
            age_hours = (
                datetime.now(UTC) - _as_aware_utc(cluster.latest_seen_at)
            ).total_seconds() / 3600
            if age_hours > 24:
                freshness = max(0, 1.0 - (age_hours / 168.0))
                reasons.append(f"Cluster is {age_hours:.1f} hours old")

            # Risk Penalty
            risk_penalty = 0.0
            source_types = {article.source.source_type for article in articles if article.source}
            if any(st in [SourceType.BOT, SourceType.AGGREGATOR] for st in source_types):
                risk_penalty = 0.1
                reasons.append("Penalty for bot/aggregator sources in cluster")

            # Final Score
            final_score = (
                (0.25 * source_reliability)
                + (0.25 * content_quality)
                + (0.30 * corroboration)
                + (0.15 * freshness)
                - (0.05 * risk_penalty)
            )
            final_score = max(0.0, min(1.0, final_score))

            score = OSINTScore(
                target_type="cluster",
                target_id=cluster.id,
                source_reliability=source_reliability,
                content_quality=content_quality,
                corroboration=corroboration,
                freshness=freshness,
                risk_penalty=risk_penalty,
                final_score=final_score,
                confidence=0.85,
                reasons=reasons,
                model_version="v1_initial_cluster",
            )
            session.add(score)
            session.commit()

            return ScoreBreakdown(
                score_id=score.id,
                source_reliability=source_reliability,
                content_quality=content_quality,
                corroboration=corroboration,
                freshness=freshness,
                risk_penalty=risk_penalty,
                final_score=final_score,
                confidence=score.confidence,
                reasons=reasons,
            )


def _as_aware_utc(value: datetime) -> datetime:
    """Return a UTC-aware datetime, treating SQLite-naive values as UTC."""

    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)
