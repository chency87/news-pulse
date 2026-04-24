"""Deterministic pre-LLM grouping and duplicate detection."""

import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from news_pulse.db.models import Article

_FIELD_KEYWORDS: dict[str, tuple[str, ...]] = {
    "conflict_security": (
        "attack",
        "war",
        "military",
        "missile",
        "troops",
        "terror",
        "security",
        "intelligence",
        "cyber",
        "cybersecurity",
    ),
    "politics": (
        "election",
        "government",
        "parliament",
        "president",
        "minister",
        "vote",
        "policy",
        "law",
    ),
    "economy": (
        "economy",
        "market",
        "trade",
        "inflation",
        "gdp",
        "finance",
        "stock",
        "business",
    ),
    "health": (
        "health",
        "virus",
        "pandemic",
        "disease",
        "vaccine",
        "outbreak",
        "hospital",
    ),
    "climate_disaster": (
        "climate",
        "flood",
        "drought",
        "earthquake",
        "wildfire",
        "storm",
        "hurricane",
        "emissions",
    ),
    "technology": (
        "ai",
        "technology",
        "software",
        "semiconductor",
        "crypto",
        "digital",
        "startup",
    ),
}

_STOP_WORDS = {
    "a",
    "an",
    "and",
    "are",
    "as",
    "at",
    "be",
    "by",
    "for",
    "from",
    "in",
    "is",
    "it",
    "new",
    "of",
    "on",
    "over",
    "said",
    "says",
    "the",
    "to",
    "with",
}


@dataclass(frozen=True)
class PrefilterResult:
    """Result of deterministic prefiltering."""

    article_id: str
    field: str
    fingerprint: str
    duplicate_of_article_id: str | None
    should_summarize: bool
    reason: str
    similarity_score: float = 0.0
    match_strategy: str = "none"


class NewsPrefilterService:
    """Group articles into fields and mark likely duplicates before LLM work."""

    def __init__(
        self,
        session: Session,
        duplicate_window_hours: int = 24,
        similarity_threshold: float = 0.62,
    ) -> None:
        self.session = session
        self.duplicate_window_hours = duplicate_window_hours
        self.similarity_threshold = similarity_threshold

    def prefilter_article(self, article_id: str) -> PrefilterResult:
        """Classify an article and mark duplicate metadata when evidence is present."""

        article = self.session.get(Article, article_id)
        if article is None:
            raise ValueError(f"Article not found: {article_id}")

        field = self.classify_field(article)
        fingerprint = self.fingerprint_article(article)
        duplicate, similarity_score, match_strategy = self._find_duplicate(
            article, field, fingerprint
        )
        duplicate_of_article_id = duplicate.id if duplicate is not None else None
        if duplicate_of_article_id is not None:
            article.duplicate_of_article_id = duplicate_of_article_id

        result = PrefilterResult(
            article_id=article.id,
            field=field,
            fingerprint=fingerprint,
            duplicate_of_article_id=duplicate_of_article_id,
            should_summarize=duplicate_of_article_id is None,
            reason="duplicate" if duplicate_of_article_id else "representative",
            similarity_score=similarity_score,
            match_strategy=match_strategy,
        )
        self._store_result(article, result)
        self.session.flush()
        return result

    def classify_field(self, article: Article) -> str:
        """Assign a coarse field using deterministic keyword evidence."""

        text = f"{article.title} {article.content}".lower()
        scores = {
            field: sum(1 for keyword in keywords if keyword in text)
            for field, keywords in _FIELD_KEYWORDS.items()
        }
        best_field, best_score = max(scores.items(), key=lambda item: item[1])
        return best_field if best_score > 0 else "general"

    def fingerprint_article(self, article: Article) -> str:
        """Build a stable fingerprint from title and leading content tokens."""

        text = f"{article.title} {article.content[:500]}".lower()
        tokens = self._tokens(text)
        return " ".join(tokens[:18])

    def _find_duplicate(
        self,
        article: Article,
        field: str,
        fingerprint: str,
    ) -> tuple[Article | None, float, str]:
        duplicate = self._find_by_canonical_url(article)
        if duplicate is not None:
            return self._representative_article(duplicate), 1.0, "canonical_url"
        if not fingerprint:
            return None, 0.0, "none"

        window_start = datetime.now(UTC) - timedelta(hours=self.duplicate_window_hours)
        stmt = (
            select(Article)
            .where(
                Article.id != article.id,
                Article.created_at >= window_start,
                Article.created_at <= article.created_at,
            )
            .order_by(Article.created_at)
            .limit(250)
        )
        best_candidate: Article | None = None
        best_score = 0.0
        best_strategy = "none"
        for candidate in self.session.execute(stmt).scalars():
            candidate_field, candidate_fingerprint = self._candidate_prefilter_values(candidate)
            if candidate_field != field:
                continue
            if candidate_fingerprint == fingerprint:
                return self._representative_article(candidate), 1.0, "fingerprint"

            score = self.similarity(article, candidate)
            if score > best_score:
                best_candidate = candidate
                best_score = score
                best_strategy = "similarity"

        if best_candidate is not None and best_score >= self.similarity_threshold:
            return self._representative_article(best_candidate), best_score, best_strategy
        return None, best_score, best_strategy

    def _find_by_canonical_url(self, article: Article) -> Article | None:
        if not article.canonical_url:
            return None
        stmt = (
            select(Article)
            .where(
                Article.id != article.id,
                Article.canonical_url == article.canonical_url,
            )
            .order_by(Article.created_at)
            .limit(1)
        )
        return self.session.execute(stmt).scalar_one_or_none()

    def _candidate_prefilter_values(self, article: Article) -> tuple[str, str]:
        prefilter = article.metadata_json.get("prefilter", {}) if article.metadata_json else {}
        if isinstance(prefilter, dict):
            field = prefilter.get("field")
            fingerprint = prefilter.get("fingerprint")
            if isinstance(field, str) and isinstance(fingerprint, str):
                return field, fingerprint
        return self.classify_field(article), self.fingerprint_article(article)

    def _representative_article(self, article: Article) -> Article:
        if article.duplicate_of_article_id:
            representative = self.session.get(Article, article.duplicate_of_article_id)
            if representative is not None:
                return representative
        return article

    def similarity(self, article: Article, candidate: Article) -> float:
        """Return a conservative lexical similarity score for two articles."""

        article_tokens = self._tokens(f"{article.title} {article.content[:700]}")
        candidate_tokens = self._tokens(f"{candidate.title} {candidate.content[:700]}")
        if not article_tokens or not candidate_tokens:
            return 0.0

        article_set = set(article_tokens)
        candidate_set = set(candidate_tokens)
        intersection = article_set & candidate_set
        union = article_set | candidate_set
        jaccard = len(intersection) / len(union) if union else 0.0
        containment = len(intersection) / min(len(article_set), len(candidate_set))

        article_bigrams = set(zip(article_tokens, article_tokens[1:], strict=False))
        candidate_bigrams = set(zip(candidate_tokens, candidate_tokens[1:], strict=False))
        bigram_union = article_bigrams | candidate_bigrams
        bigram_jaccard = (
            len(article_bigrams & candidate_bigrams) / len(bigram_union)
            if bigram_union
            else 0.0
        )

        return (0.45 * containment) + (0.35 * jaccard) + (0.20 * bigram_jaccard)

    def _tokens(self, text: str) -> list[str]:
        return [
            self._stem(token)
            for token in re.findall(r"[a-z0-9]+", text.lower())
            if len(token) > 2 and token not in _STOP_WORDS
        ]

    def _stem(self, token: str) -> str:
        for suffix in ("ing", "ed", "es", "s"):
            if len(token) > len(suffix) + 3 and token.endswith(suffix):
                return token[: -len(suffix)]
        return token

    def _store_result(self, article: Article, result: PrefilterResult) -> None:
        metadata = dict(article.metadata_json or {})
        metadata["prefilter"] = {
            "field": result.field,
            "fingerprint": result.fingerprint,
            "duplicate_of_article_id": result.duplicate_of_article_id,
            "should_summarize": result.should_summarize,
            "reason": result.reason,
            "similarity_score": result.similarity_score,
            "match_strategy": result.match_strategy,
        }
        article.metadata_json = metadata
