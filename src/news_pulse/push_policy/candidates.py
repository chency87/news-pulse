"""Build normalized push policy candidates from database records."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from news_pulse.db.models import Article, Cluster, OSINTScore, Source, TrendSnapshot
from news_pulse.push_policy.models import CandidateContext


def article_candidate(session: Session, article: Article) -> CandidateContext:
    """Build a push policy candidate for an article."""

    source = session.get(Source, article.source_id)
    metadata = article.metadata_json if isinstance(article.metadata_json, dict) else {}
    prefilter = metadata.get("prefilter", {}) if isinstance(metadata.get("prefilter"), dict) else {}
    topics = _string_list(metadata.get("topics"))
    field = prefilter.get("field")
    fields = [field] if isinstance(field, str) and field else []
    severity = metadata.get("estimated_severity")
    return CandidateContext(
        candidate_type="article",
        candidate_id=article.id,
        title=article.title,
        summary=article.summary or "",
        content=article.content or "",
        fields=fields,
        topics=topics,
        regions=[article.region] if article.region else [],
        source_regions=[article.source_region] if article.source_region else [],
        source_types=[source.source_type] if source else [],
        source_tiers=[source.fetch_tier] if source else [],
        source_ids=[article.source_id],
        severity=str(severity) if isinstance(severity, str) else None,
        verification_status=article.verification_status,
        language=article.language,
        created_at=article.created_at,
    )


def cluster_candidate(session: Session, cluster: Cluster) -> CandidateContext:
    """Build a push policy candidate for a cluster."""

    score = session.execute(
        select(OSINTScore)
        .where(OSINTScore.target_type == "cluster", OSINTScore.target_id == cluster.id)
        .order_by(OSINTScore.created_at.desc())
        .limit(1)
    ).scalar_one_or_none()
    metadata = cluster.metadata_json if isinstance(cluster.metadata_json, dict) else {}
    field = metadata.get("field")
    return CandidateContext(
        candidate_type="cluster",
        candidate_id=cluster.id,
        title=cluster.title,
        summary=cluster.summary or "",
        fields=[field] if isinstance(field, str) and field else [],
        topics=_string_list(cluster.topics),
        regions=[cluster.region] if cluster.region else [],
        severity=cluster.severity,
        confidence=cluster.confidence,
        osint_quality=score.final_score if score else None,
        source_count=cluster.source_count,
        source_diversity=cluster.source_diversity,
        velocity=cluster.velocity,
        created_at=cluster.created_at,
    )


def trend_candidate(trend: TrendSnapshot) -> CandidateContext:
    """Build a push policy candidate for a trend snapshot."""

    metadata = trend.metadata_json if isinstance(trend.metadata_json, dict) else {}
    return CandidateContext(
        candidate_type="trend",
        candidate_id=trend.id,
        title=f"{trend.scope}: {trend.key}",
        fields=[trend.scope],
        topics=[trend.key],
        severity=trend.level,
        trend_multiplier=trend.multiplier,
        created_at=trend.created_at,
        content=str(metadata.get("kind", "")),
    )


def build_candidate(
    session: Session,
    candidate_type: str,
    candidate_id: str,
) -> CandidateContext:
    """Load a database record and convert it to a policy candidate."""

    if candidate_type == "article":
        article = session.get(Article, candidate_id)
        if article is None:
            raise ValueError(f"Article not found: {candidate_id}")
        return article_candidate(session, article)
    if candidate_type == "cluster":
        cluster = session.get(Cluster, candidate_id)
        if cluster is None:
            raise ValueError(f"Cluster not found: {candidate_id}")
        return cluster_candidate(session, cluster)
    if candidate_type == "trend":
        trend = session.get(TrendSnapshot, candidate_id)
        if trend is None:
            raise ValueError(f"Trend not found: {candidate_id}")
        return trend_candidate(trend)
    raise ValueError(f"Unsupported candidate type: {candidate_type}")


def _string_list(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, str) and item]
