"""Delivery-time alert localization."""

import logging

from news_pulse.ai import get_llm_service
from news_pulse.ai.service import LLMError
from news_pulse.db.models import Alert

logger = logging.getLogger(__name__)

_SOURCE_LANGUAGES = {"", "en", "en-us", "en_us", "english"}


async def localize_alert(alert: Alert, target_language: str | None) -> Alert:
    """Return an alert copy translated for delivery, falling back to original text."""

    if not target_language or target_language.strip().casefold() in _SOURCE_LANGUAGES:
        return alert

    language = target_language.strip()
    try:
        service = get_llm_service()
        if not service.is_available():
            logger.info("Skipping delivery localization; LLM service is unavailable")
            return alert
        translated = await service.translate_news_delivery(
            title=alert.title,
            summary=alert.summary or "",
            target_language=language,
        )
        title = translated["title"]
        summary = translated["summary"]
    except LLMError as exc:
        logger.warning(
            "Delivery localization skipped for alert %s to %s: %s",
            alert.id,
            language,
            exc,
        )
        return alert
    except Exception as exc:
        logger.warning(
            f"Delivery localization failed for alert {alert.id} to {language}: {exc}",
            exc_info=True,
        )
        return alert

    return Alert(
        id=alert.id,
        cluster_id=alert.cluster_id,
        title=title.strip() or alert.title,
        summary=summary.strip() or alert.summary,
        severity=alert.severity,
        confidence=alert.confidence,
        osint_quality_score=alert.osint_quality_score,
        reasons=alert.reasons,
        matched_rule_ids=alert.matched_rule_ids,
        status=alert.status,
        created_at=alert.created_at,
        updated_at=alert.updated_at,
    )
