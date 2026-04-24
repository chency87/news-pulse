"""Structured logging with trace context and error tracking."""

import logging
import sys
from typing import Any

import structlog

from news_pulse.config import get_settings


def configure_logging(
    level: str | None = None,
    json_output: bool = True,
) -> None:
    """Configure logging with structured output."""

    settings = get_settings()
    log_level = level or settings.log_level

    logging.basicConfig(
        level=getattr(logging, log_level),
        format="%(message)s",
        stream=sys.stdout,
    )

    processors = [
        structlog.contextvars.merge_contextvars,
        structlog.processors.add_log_level,
        structlog.processors.TimeStamper(fmt="iso"),
        structlog.processors.StackInfoRenderer(),
    ]

    if json_output:
        processors.append(structlog.processors.JSONRenderer())
    else:
        processors.append(structlog.dev.ConsoleRenderer())

    structlog.configure(
        processors=processors,
        wrapper_class=structlog.make_filtering_bound_logger(
            getattr(logging, log_level)
        ),
        context_class=dict,
        logger_factory=structlog.PrintLoggerFactory(),
        cache_logger_on_first_use=True,
    )


class Logger:
    """Logger with trace context."""

    def __init__(self, name: str) -> None:
        self.logger = structlog.get_logger(name)
        self._context: dict[str, Any] = {}

    def bind(self, **kwargs) -> "Logger":
        """Bind context to logger."""
        logger = Logger(self.logger.name)
        logger._context = {**self._context, **kwargs}
        return logger

    def with_trace(self, trace_id: str) -> "Logger":
        """Add trace_id to context."""
        return self.bind(trace_id=trace_id)

    def _log(self, level: str, message: str, **kwargs) -> None:
        context = {**self._context, **kwargs}
        getattr(self.logger, level)(message, **context)

    def debug(self, message: str, **kwargs) -> None:
        self._log("debug", message, **kwargs)

    def info(self, message: str, **kwargs) -> None:
        self._log("info", message, **kwargs)

    def warning(self, message: str, **kwargs) -> None:
        self._log("warning", message, **kwargs)

    def error(self, message: str, **kwargs) -> None:
        self._log("error", message, **kwargs)

    def critical(self, message: str, **kwargs) -> None:
        self._log("critical", message, **kwargs)


class PipelineLogger(Logger):
    """Logger specialized for pipeline operations."""

    def log_event(
        self,
        stage: str,
        event_type: str,
        trace_id: str,
        **context: Any,
    ) -> None:
        """Log a pipeline event."""
        self.info(
            f"[{stage}] {event_type}",
            stage=stage,
            event_type=event_type,
            trace_id=trace_id,
            **context,
        )

    def log_handler_start(self, handler: str, trace_id: str) -> None:
        """Log handler starting."""
        self.debug(f"Starting handler: {handler}", handler=handler, trace_id=trace_id)

    def log_handler_complete(
        self,
        handler: str,
        trace_id: str,
        duration_ms: float,
    ) -> None:
        """Log handler completion."""
        self.debug(
            f"Handler complete: {handler}",
            handler=handler,
            trace_id=trace_id,
            duration_ms=duration_ms,
        )

    def log_handler_error(
        self,
        handler: str,
        trace_id: str,
        error: Exception,
    ) -> None:
        """Log handler error."""
        self.error(
            f"Handler error: {handler}",
            handler=handler,
            trace_id=trace_id,
            error_type=type(error).__name__,
            error_message=str(error),
        )

    def log_retry(
        self,
        handler: str,
        trace_id: str,
        retry_count: int,
        error: Exception,
    ) -> None:
        """Log retry attempt."""
        self.warning(
            f"Retry {retry_count}: {handler}",
            handler=handler,
            trace_id=trace_id,
            retry_count=retry_count,
            error=str(error),
        )


def get_logger(name: str) -> Logger:
    """Get a logger instance."""
    return Logger(name)


def get_pipeline_logger(name: str = "pipeline") -> PipelineLogger:
    """Get a pipeline logger."""
    return PipelineLogger(name)


__all__ = [
    "configure_logging",
    "Logger",
    "PipelineLogger",
    "get_logger",
    "get_pipeline_logger",
]