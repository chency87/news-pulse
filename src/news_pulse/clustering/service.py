"""Deterministic article clustering service."""

from datetime import datetime
from typing import Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from news_pulse.db.models import (
    AlertSeverity,
    Article,
    Cluster,
    ClusterArticle,
    Region,
)

_SEVERITY_RANK = {
    AlertSeverity.LOW.value: 0,
    AlertSeverity.MEDIUM.value: 1,
    AlertSeverity.HIGH.value: 2,
    AlertSeverity.CRITICAL.value: 3,
}


class ClusteringService:
    """Create and maintain story clusters from enriched articles."""

    def __init__(self, session_factory: Callable[[], Session] | Session) -> None:
        if isinstance(session_factory, Session):
            self.session_factory = lambda: session_factory
        else:
            self.session_factory = session_factory

    @classmethod
    def create(cls, session_factory: Callable[[], Session]) -> "ClusteringService":
        """Factory: create service."""
        return cls(session_factory=session_factory)

    def cluster_article(self, article_id: str) -> str:
        """Attach an article to a cluster and return the cluster ID."""
        with self.session_factory() as session:
            article = session.get(Article, article_id)
            if article is None:
                raise ValueError(f"Article not found: {article_id}")

            cluster = self._resolve_cluster_session(session, article)
            article.cluster_id = cluster.id
            self._ensure_cluster_link_session(session, cluster.id, article.id)
            self._refresh_cluster_session(session, cluster.id)
            session.commit()
            return cluster.id

    def _resolve_cluster_session(self, session: Session, article: Article) -> Cluster:
        if article.cluster_id:
            existing = session.get(Cluster, article.cluster_id)
            if existing is not None:
                return existing

        duplicate_cluster = self._find_cluster_by_duplicate_of_session(session, article)
        if duplicate_cluster is not None:
            return duplicate_cluster

        canonical_match = self._find_cluster_by_canonical_url_session(session, article)
        if canonical_match is not None:
            return canonical_match

        cluster = self._create_cluster(article)
        session.add(cluster)
        session.flush()
        return cluster

    def _find_cluster_by_duplicate_of_session(self, session: Session, article: Article) -> Cluster | None:
        if not article.duplicate_of_article_id:
            return None
        representative = session.get(Article, article.duplicate_of_article_id)
        if representative is None or representative.cluster_id is None:
            return None
        return session.get(Cluster, representative.cluster_id)

    def _find_cluster_by_canonical_url_session(self, session: Session, article: Article) -> Cluster | None:
        if not article.canonical_url:
            return None

        stmt = (
            select(Article)
            .where(
                Article.id != article.id,
                Article.canonical_url == article.canonical_url,
                Article.cluster_id.is_not(None),
            )
            .order_by(Article.created_at)
            .limit(1)
        )
        matching_article = session.execute(stmt).scalar_one_or_none()
        if matching_article is None or matching_article.cluster_id is None:
            return None
        return session.get(Cluster, matching_article.cluster_id)

    def _create_cluster(self, article: Article) -> Cluster:
        observed_at = article.published_at or article.fetched_at
        return Cluster(
            title=article.title,
            summary=article.summary or self._summarize_content(article.content),
            first_seen_at=observed_at,
            latest_seen_at=observed_at,
            region=article.region,
            topics=self._article_topics(article),
            source_count=1,
            source_diversity=1,
            velocity=1.0,
            severity=self._article_severity(article),
            confidence=0.6,
            metadata_json={"canonical_url": article.canonical_url} if article.canonical_url else {},
        )

    def _ensure_cluster_link_session(self, session: Session, cluster_id: str, article_id: str) -> None:
        stmt = select(ClusterArticle).where(
            ClusterArticle.cluster_id == cluster_id,
            ClusterArticle.article_id == article_id,
        )
        if session.execute(stmt).scalar_one_or_none() is not None:
            return
        session.add(
            ClusterArticle(
                cluster_id=cluster_id,
                article_id=article_id,
                similarity_score=1.0,
            )
        )

    def _refresh_cluster_session(self, session: Session, cluster_id: str) -> None:
        cluster = session.get(Cluster, cluster_id)
        if cluster is None:
            raise ValueError(f"Cluster not found: {cluster_id}")

        articles = list(
            session.execute(select(Article).where(Article.cluster_id == cluster_id))
            .scalars()
            .all()
        )
        if not articles:
            return

        cluster.title = self._representative_title(articles)
        cluster.summary = self._representative_summary(articles)
        cluster.first_seen_at = min(self._observed_at(article) for article in articles)
        cluster.latest_seen_at = max(self._observed_at(article) for article in articles)
        cluster.region = self._cluster_region(articles)
        cluster.topics = sorted(
            {topic for article in articles for topic in self._article_topics(article)}
        )
        cluster.source_count = len(articles)
        cluster.source_diversity = len({article.source_id for article in articles})
        cluster.velocity = float(len(articles))
        cluster.severity = max(
            (self._article_severity(article) for article in articles),
            key=lambda severity: _SEVERITY_RANK.get(severity, 0),
        )
        cluster.confidence = min(1.0, 0.5 + (0.1 * cluster.source_diversity))

    def _representative_title(self, articles: list[Article]) -> str:
        return max(articles, key=lambda article: len(article.title)).title

    def _representative_summary(self, articles: list[Article]) -> str:
        for article in sorted(articles, key=self._observed_at, reverse=True):
            if article.summary:
                return article.summary
        return self._summarize_content(articles[0].content)

    def _observed_at(self, article: Article) -> datetime:
        return article.published_at or article.fetched_at

    def _cluster_region(self, articles: list[Article]) -> str:
        regions = {article.region for article in articles if article.region}
        if len(regions) == 1:
            return regions.pop()
        return Region.ALL.value

    def _article_topics(self, article: Article) -> list[str]:
        topics = article.metadata_json.get("topics", []) if article.metadata_json else []
        if not isinstance(topics, list):
            return []
        return [topic for topic in topics if isinstance(topic, str)]

    def _article_severity(self, article: Article) -> str:
        severity = (
            article.metadata_json.get("estimated_severity") if article.metadata_json else None
        )
        return severity if isinstance(severity, str) and severity in _SEVERITY_RANK else "low"

    def _summarize_content(self, content: str) -> str:
        if not content: return ""
        if len(content) <= 240:
            return content
        return content[:237].rstrip() + "..."
