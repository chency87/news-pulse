"""API routes package."""

from news_pulse.api.routes import (
    alerts,
    articles,
    clusters,
    sources,
    stream,
    system,
)

__all__ = [
    "sources",
    "articles",
    "clusters",
    "alerts",
    "system",
    "stream",
]