"""Runtime orchestration helpers."""

from typing import Any

__all__ = ["SystemSupervisor", "run_ingest_once"]


def __getattr__(name: str) -> Any:
    if name in __all__:
        from news_pulse.runtime import supervisor

        return getattr(supervisor, name)
    raise AttributeError(name)
