"""Deterministic push policy match helpers."""

import re
import unicodedata
from collections.abc import Iterable
from typing import Any

from news_pulse.push_policy.models import CandidateContext


def _string_list(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, str) and item]


def _number(value: object) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        return float(value)
    return None


def normalize_text(value: str) -> str:
    """Normalize text for deterministic phrase matching."""

    normalized = unicodedata.normalize("NFKC", value).casefold()
    normalized = re.sub(r"[^\w]+", " ", normalized)
    return re.sub(r"\s+", " ", normalized).strip()


def phrase_in_text(phrase: str, text: str) -> bool:
    """Return whether a normalized phrase appears with word boundaries."""

    normalized_phrase = normalize_text(phrase)
    normalized_text = normalize_text(text)
    if not normalized_phrase:
        return False
    return bool(re.search(rf"(?<!\w){re.escape(normalized_phrase)}(?!\w)", normalized_text))


def _intersects(expected: Iterable[str], actual: Iterable[str]) -> bool:
    expected_set = {item.casefold() for item in expected}
    actual_set = {item.casefold() for item in actual}
    return bool(expected_set & actual_set)


def _contains_all(expected: Iterable[str], actual: Iterable[str]) -> bool:
    expected_set = {item.casefold() for item in expected}
    actual_set = {item.casefold() for item in actual}
    return expected_set.issubset(actual_set)


def _matches_any_none(
    conditions: dict[str, Any],
    candidate_values: list[str],
    any_key: str,
    all_key: str,
    none_key: str,
) -> bool:
    any_values = _string_list(conditions.get(any_key))
    all_values = _string_list(conditions.get(all_key))
    none_values = _string_list(conditions.get(none_key))

    if any_values and not _intersects(any_values, candidate_values):
        return False
    if all_values and not _contains_all(all_values, candidate_values):
        return False
    if none_values and _intersects(none_values, candidate_values):
        return False
    return True


def _text_matches(conditions: dict[str, Any], candidate: CandidateContext) -> bool:
    text = " ".join([candidate.title, candidate.summary, candidate.content])

    keywords_any = _string_list(conditions.get("keywords_any"))
    if keywords_any and not any(phrase_in_text(keyword, text) for keyword in keywords_any):
        return False

    keywords_all = _string_list(conditions.get("keywords_all"))
    if keywords_all and not all(phrase_in_text(keyword, text) for keyword in keywords_all):
        return False

    keywords_none = _string_list(conditions.get("keywords_none"))
    if keywords_none and any(phrase_in_text(keyword, text) for keyword in keywords_none):
        return False

    return True


def _threshold_matches(
    conditions: dict[str, Any],
    key: str,
    actual: float | int | None,
) -> bool:
    minimum = _number(conditions.get(key))
    if minimum is None:
        return True
    if actual is None:
        return False
    return float(actual) >= minimum


def matches_conditions(conditions: dict[str, Any], candidate: CandidateContext) -> bool:
    """Return whether a candidate matches push rule conditions."""

    if not conditions:
        return True

    if not _matches_any_none(conditions, candidate.fields, "fields", "fields_all", "fields_none"):
        return False
    if not _matches_any_none(conditions, candidate.topics, "topics", "topics_all", "topics_none"):
        return False
    if not _matches_any_none(
        conditions,
        candidate.entities,
        "entities_any",
        "entities_all",
        "entities_none",
    ):
        return False

    for key, actual_values in {
        "regions": candidate.regions,
        "source_regions": candidate.source_regions,
        "source_types": candidate.source_types,
        "source_tiers": candidate.source_tiers,
        "source_ids": candidate.source_ids,
    }.items():
        expected = _string_list(conditions.get(key))
        if expected and not _intersects(expected, actual_values):
            return False

    severities = _string_list(conditions.get("severities"))
    if severities and (
        candidate.severity is None or not _intersects(severities, [candidate.severity])
    ):
        return False

    verification_status = conditions.get("verification_status")
    if (
        isinstance(verification_status, str)
        and candidate.verification_status != verification_status
    ):
        return False

    language = conditions.get("language")
    if isinstance(language, str) and candidate.language != language:
        return False

    if not _text_matches(conditions, candidate):
        return False

    return all(
        [
            _threshold_matches(conditions, "min_confidence", candidate.confidence),
            _threshold_matches(conditions, "min_osint_quality", candidate.osint_quality),
            _threshold_matches(conditions, "min_source_count", candidate.source_count),
            _threshold_matches(conditions, "min_source_diversity", candidate.source_diversity),
            _threshold_matches(conditions, "min_velocity", candidate.velocity),
            _threshold_matches(conditions, "min_trend_multiplier", candidate.trend_multiplier),
        ]
    )
