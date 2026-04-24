"""Trend and anomaly detection service with baseline calculations."""

from datetime import UTC, datetime, timedelta
from typing import Callable

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from news_pulse.db.models import Article, Source, TrendSnapshot


class TrendDetectionService:
    """Compute regional, source, topic, and entity activity snapshots."""

    def __init__(self, session_factory: Callable[[], Session] | Session):
        if isinstance(session_factory, Session):
            self.session_factory = lambda: session_factory
        else:
            self.session_factory = session_factory

    @classmethod
    def create(cls, session_factory: Callable[[], Session]) -> "TrendDetectionService":
        """Factory: create service."""
        return cls(session_factory=session_factory)

    def calculate_region_activity(
        self,
        window_minutes: int = 360,
        min_confidence: float = 0.5,
    ) -> list[str]:
        """Persist region trend snapshots with baseline support."""
        with self.session_factory() as session:
            now = datetime.now(UTC)
            window_start = now - timedelta(minutes=window_minutes)

            stmt = (
                select(Article.region, func.count(Article.id))
                .where(Article.created_at >= window_start)
                .group_by(Article.region)
            )
            results = session.execute(stmt).all()
            snapshot_ids = []

            for region, count in results:
                if not region:
                    continue

                baseline = self._get_region_baseline_session(session, region)
                baseline = baseline or self._calculate_dynamic_baseline_session(session, region, window_minutes)
                multiplier = count / baseline if baseline > 0 else 0
                level = self._compute_level(multiplier)

                if baseline > 0:
                    confidence = min(1.0, count / 100)
                else:
                    confidence = 0.0

                if confidence < min_confidence:
                    level = "insufficient_data"

                snapshot = TrendSnapshot(
                    scope="region",
                    key=region,
                    window_minutes=window_minutes,
                    count=count,
                    baseline=baseline,
                    multiplier=multiplier,
                    level=level,
                    metadata_json={"confidence": confidence},
                )
                session.add(snapshot)
                session.flush()
                snapshot_ids.append(snapshot.id)

            session.commit()
            return snapshot_ids

    def calculate_source_activity(
        self,
        window_minutes: int = 360,
        min_confidence: float = 0.5,
    ) -> list[str]:
        """Persist source anomaly snapshots with baseline calculations."""
        with self.session_factory() as session:
            now = datetime.now(UTC)
            window_start = now - timedelta(minutes=window_minutes)

            stmt = (
                select(Article.source_id, func.count(Article.id))
                .where(Article.created_at >= window_start)
                .group_by(Article.source_id)
            )
            results = session.execute(stmt).all()
            snapshot_ids = []

            for source_id, count in results:
                source = session.get(Source, source_id)
                if not source:
                    continue

                baseline = source.baseline_posts_per_day
                if not baseline:
                    continue

                baseline_per_window = (baseline / (24 * 60)) * window_minutes
                multiplier = count / baseline_per_window if baseline_per_window > 0 else 0
                level = self._compute_level(multiplier)

                confidence = min(1.0, count / 20)
                if confidence < min_confidence:
                    level = "insufficient_data"

                if level not in ["normal", "insufficient_data"]:
                    snapshot = TrendSnapshot(
                        scope="source",
                        key=source_id,
                        window_minutes=window_minutes,
                        count=count,
                        baseline=baseline_per_window,
                        multiplier=multiplier,
                        level=level,
                        metadata_json={
                            "confidence": confidence,
                            "source_name": source.name,
                        },
                    )
                    session.add(snapshot)
                    session.flush()
                    snapshot_ids.append(snapshot.id)

            session.commit()
            return snapshot_ids

    def calculate_topic_velocity(
        self,
        window_minutes: int = 360,
        min_count: int = 5,
    ) -> list[str]:
        """Persist topic velocity snapshots."""
        with self.session_factory() as session:
            now = datetime.now(UTC)
            window_start = now - timedelta(minutes=window_minutes)

            stmt = select(Article).where(Article.created_at >= window_start)
            results = session.execute(stmt).scalars().all()
            topic_counts: dict[str, int] = {}

            for article in results:
                topics = article.metadata_json.get("topics", []) if article.metadata_json else []
                if isinstance(topics, list):
                    for topic in topics:
                        if not isinstance(topic, str):
                            continue
                        topic_counts[topic] = topic_counts.get(topic, 0) + 1

            snapshot_ids = []
            for topic, count in topic_counts.items():
                if count < min_count:
                    continue

                level = "high" if count > 20 else "medium"
                snapshot = TrendSnapshot(
                    scope="topic",
                    key=topic,
                    window_minutes=window_minutes,
                    count=count,
                    level=level,
                )
                session.add(snapshot)
                session.flush()
                snapshot_ids.append(snapshot.id)

            session.commit()
            return snapshot_ids

    def calculate_entity_velocity(
        self,
        window_minutes: int = 360,
    ) -> list[str]:
        """Persist entity velocity snapshots."""
        from sqlalchemy import text
        with self.session_factory() as session:
            now = datetime.now(UTC)
            window_start = now - timedelta(minutes=window_minutes)

            stmt = text("""
                select e.canonical_name, e.kind, count(ae.article_id)
                from article_entities ae
                join articles a on ae.article_id = a.id
                join entities e on ae.entity_id = e.id
                where a.created_at >= :window_start
                group by e.id
                having count(ae.article_id) > 3
            """)
            results = session.execute(
                stmt, {"window_start": window_start}
            ).fetchall()

            snapshot_ids = []
            for name, kind, count in results:
                level = "high" if count > 10 else "medium"
                snapshot = TrendSnapshot(
                    scope="entity",
                    key=f"{kind}:{name}",
                    window_minutes=window_minutes,
                    count=count,
                    level=level,
                    metadata_json={"kind": kind, "name": name},
                )
                session.add(snapshot)
                session.flush()
                snapshot_ids.append(snapshot.id)

            session.commit()
            return snapshot_ids

    def get_trends(
        self,
        scope: str | None = None,
        min_level: str | None = None,
        window_minutes: int | None = None,
    ) -> list[TrendSnapshot]:
        """Get trend snapshots with filters."""
        with self.session_factory() as session:
            stmt = select(TrendSnapshot)
            if scope:
                stmt = stmt.where(TrendSnapshot.scope == scope)
            if min_level:
                level_order = {"low": 0, "medium": 1, "high": 2}
                stmt = stmt.where(
                    TrendSnapshot.level.in_(
                        k for k, v in level_order.items()
                        if v >= level_order.get(min_level, 0)
                    )
                )
            if window_minutes:
                stmt = stmt.where(TrendSnapshot.window_minutes == window_minutes)
            return list(session.execute(stmt).scalars().all())

    def get_anomalies(
        self,
        min_multiplier: float = 2.0,
    ) -> list[TrendSnapshot]:
        """Get anomalous trends exceeding threshold."""
        return self.get_trends(min_level="medium")

    def _get_region_baseline_session(self, session: Session, region: str) -> float:
        """Get stored baseline for region."""
        stmt = (
            select(func.avg(TrendSnapshot.count))
            .where(
                TrendSnapshot.scope == "region",
                TrendSnapshot.key == region,
            )
        )
        result = session.execute(stmt).scalar()
        return float(result) if result else 0.0

    def _calculate_dynamic_baseline_session(
        self,
        session: Session,
        region: str,
        window_minutes: int,
    ) -> float:
        """Calculate baseline from historical data."""
        now = datetime.now(UTC)
        historical_start = now - timedelta(days=7)

        stmt = (
            select(func.count(Article.id))
            .where(
                Article.region == region,
                Article.created_at >= historical_start,
            )
        )
        total = session.execute(stmt).scalar() or 0

        windows_per_day = (24 * 60) / window_minutes
        avg_per_window = total / (7 * windows_per_day) if windows_per_day > 0 else 0

        return float(avg_per_window)

    def _compute_level(self, multiplier: float) -> str:
        """Compute level from multiplier."""
        if multiplier > 5:
            return "high"
        if multiplier > 2:
            return "medium"
        if multiplier >= 0.5:
            return "normal"
        return "low"


class BaselineCalculator:
    """Calculate and store baselines for sources and regions."""

    def __init__(self, session_factory: Callable[[], Session] | Session):
        if isinstance(session_factory, Session):
            self.session_factory = lambda: session_factory
        else:
            self.session_factory = session_factory

    @classmethod
    def create(cls, session_factory: Callable[[], Session]) -> "BaselineCalculator":
        """Factory: create service."""
        return cls(session_factory=session_factory)

    def compute_source_baselines(
        self,
        lookback_days: int = 7,
    ) -> dict[str, float]:
        """Compute baseline posts per day for all sources."""
        with self.session_factory() as session:
            now = datetime.now(UTC)
            start = now - timedelta(days=lookback_days)

            stmt = (
                select(Article.source_id, func.count(Article.id))
                .where(Article.created_at >= start)
                .group_by(Article.source_id)
            )
            results = session.execute(stmt).all()

            baselines = {}
            for source_id, count in results:
                baseline = count / lookback_days if lookback_days > 0 else 0
                baselines[source_id] = baseline

            return baselines

    def update_source_baselines(
        self,
        lookback_days: int = 7,
    ) -> int:
        """Update source baseline_posts_per_day from history."""
        baselines = self.compute_source_baselines(lookback_days)
        updated = 0

        with self.session_factory() as session:
            for source_id, baseline in baselines.items():
                source = session.get(Source, source_id)
                if source:
                    source.baseline_posts_per_day = baseline
                    updated += 1
            session.commit()
            
        return updated
