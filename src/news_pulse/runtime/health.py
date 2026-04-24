"""Reusable runtime health checks."""

from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from news_pulse.config import get_settings
from news_pulse.db.session import get_session


@dataclass(frozen=True)
class ComponentHealth:
    """Status for one runtime component."""

    status: str
    detail: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class DeepHealthReport:
    """Aggregate deep health report."""

    status: str
    components: dict[str, ComponentHealth]

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "components": {
                name: {
                    "status": component.status,
                    "detail": component.detail,
                    "metadata": component.metadata,
                }
                for name, component in self.components.items()
            },
        }


def run_deep_health(
    require_redis: bool = False,
    check_llm: bool = True,
) -> DeepHealthReport:
    """Run health checks for database, Redis, settings, and optional LLM."""

    components = {
        "settings": _check_settings(),
        "database": _check_database(),
        "redis": _check_redis(required=require_redis),
    }
    if check_llm:
        components["llm"] = _check_llm()

    if any(component.status == "unhealthy" for component in components.values()):
        status = "unhealthy"
    elif any(component.status == "degraded" for component in components.values()):
        status = "degraded"
    else:
        status = "healthy"
    return DeepHealthReport(status=status, components=components)


def _check_settings() -> ComponentHealth:
    settings = get_settings()
    return ComponentHealth(
        status="healthy",
        detail="settings loaded",
        metadata={
            "environment": settings.environment,
            "storage_mode": settings.storage_mode,
            "broker_transport": settings.broker_transport,
        },
    )


def _check_database() -> ComponentHealth:
    try:
        with get_session() as session:
            session.execute(text("select 1")).scalar_one()
        return ComponentHealth(status="healthy", detail="database query succeeded")
    except SQLAlchemyError as exc:
        return ComponentHealth(status="unhealthy", detail=type(exc).__name__)


def _check_redis(required: bool = False) -> ComponentHealth:
    try:
        from news_pulse.broker.redis_state import get_redis

        redis = get_redis()
        redis.ping()
        return ComponentHealth(status="healthy", detail="redis ping succeeded")
    except Exception as exc:
        return ComponentHealth(
            status="unhealthy" if required else "degraded",
            detail=f"{type(exc).__name__}: {exc}",
        )


def _check_llm() -> ComponentHealth:
    try:
        from news_pulse.ai import get_llm_service

        service = get_llm_service()
        if service.is_available():
            return ComponentHealth(status="healthy", detail="llm provider configured")
        return ComponentHealth(status="degraded", detail="llm provider not configured")
    except Exception as exc:
        return ComponentHealth(status="degraded", detail=f"{type(exc).__name__}: {exc}")
