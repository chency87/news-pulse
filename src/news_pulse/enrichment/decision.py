"""Deterministic LLM usage decisions for enrichment."""

from dataclasses import dataclass
from typing import Literal

from news_pulse.db.models import Article
from news_pulse.prefilter import PrefilterResult

EnrichmentAction = Literal["reuse_duplicate", "show_original", "llm", "fetch_then_decide"]


@dataclass(frozen=True)
class EnrichmentDecision:
    """Decision controlling expensive enrichment work for one article."""

    action: EnrichmentAction
    allow_summary_llm: bool
    allow_entity_llm: bool
    should_fetch_full_content: bool
    summary_source: str
    reason: str

    def to_metadata(self) -> dict[str, object]:
        """Serialize for Article metadata."""

        return {
            "action": self.action,
            "allow_summary_llm": self.allow_summary_llm,
            "allow_entity_llm": self.allow_entity_llm,
            "should_fetch_full_content": self.should_fetch_full_content,
            "summary_source": self.summary_source,
            "reason": self.reason,
        }


@dataclass(frozen=True)
class EnrichmentDecisionPolicy:
    """Policy that decides whether enrichment should call the LLM."""

    enabled: bool = True
    min_content_chars_for_llm: int = 40
    high_value_fields: tuple[str, ...] = (
        "conflict_security",
        "politics",
        "economy",
        "health",
        "climate_disaster",
        "technology",
    )
    low_value_fields: tuple[str, ...] = ("general",)
    force_llm_fields: tuple[str, ...] = ()
    skip_llm_fields: tuple[str, ...] = ()

    def decide(
        self,
        article: Article,
        prefilter_result: PrefilterResult,
        needs_full_content: bool,
    ) -> EnrichmentDecision:
        """Return the enrichment decision for an article after prefiltering."""

        if not self.enabled:
            return EnrichmentDecision(
                action="llm",
                allow_summary_llm=prefilter_result.should_summarize,
                allow_entity_llm=prefilter_result.should_summarize,
                should_fetch_full_content=needs_full_content and prefilter_result.should_summarize,
                summary_source="llm_or_deterministic",
                reason="policy_disabled",
            )

        if prefilter_result.duplicate_of_article_id:
            return EnrichmentDecision(
                action="reuse_duplicate",
                allow_summary_llm=False,
                allow_entity_llm=False,
                should_fetch_full_content=False,
                summary_source="representative",
                reason="duplicate_reuse_representative",
            )

        if needs_full_content:
            return EnrichmentDecision(
                action="fetch_then_decide",
                allow_summary_llm=False,
                allow_entity_llm=False,
                should_fetch_full_content=True,
                summary_source="pending_full_content",
                reason="weak_content_fetch_first",
            )

        field = prefilter_result.field
        content_length = len((article.content or "").strip())
        if field in self.force_llm_fields:
            return self._llm("force_llm_field")
        if field in self.skip_llm_fields:
            return self._show_original("skip_llm_field")
        if content_length < self.min_content_chars_for_llm:
            return self._show_original("content_too_short")
        if field in self.low_value_fields and field not in self.high_value_fields:
            return self._show_original("low_value_field")
        if field in self.high_value_fields:
            return self._llm("representative_high_value_field")
        return self._show_original("field_not_high_value")

    def _llm(self, reason: str) -> EnrichmentDecision:
        return EnrichmentDecision(
            action="llm",
            allow_summary_llm=True,
            allow_entity_llm=False,
            should_fetch_full_content=False,
            summary_source="llm",
            reason=reason,
        )

    def _show_original(self, reason: str) -> EnrichmentDecision:
        return EnrichmentDecision(
            action="show_original",
            allow_summary_llm=False,
            allow_entity_llm=False,
            should_fetch_full_content=False,
            summary_source="original",
            reason=reason,
        )
