"""Application settings.

Settings are loaded from environment variables, `.env`, and the central
`news_pulse.toml` file. Do not print setting values in logs because connection
strings can contain credentials.
"""

import os
import tomllib
from functools import lru_cache
from pathlib import Path
from typing import Any

from pydantic import Field
from pydantic.fields import FieldInfo
from pydantic_settings import BaseSettings, PydanticBaseSettingsSource, SettingsConfigDict

CONFIG_PATH_ENV = "NEWS_PULSE_CONFIG"
DEFAULT_CONFIG_PATH = Path(__file__).resolve().parents[2] / "news_pulse.toml"

_TOML_FIELD_PATHS: dict[str, tuple[str, str]] = {
    "app_name": ("app", "name"),
    "environment": ("app", "environment"),
    "log_level": ("app", "log_level"),
    "database_url": ("database", "url"),
    "redis_url": ("redis", "url"),
    "broker_transport": ("broker", "transport"),
    "zmq_ingest_bind": ("broker", "ingest_bind"),
    "zmq_events_bind": ("broker", "events_bind"),
    "zmq_tasks_bind": ("broker", "tasks_bind"),
    "source_fetch_timeout_seconds": ("ingestion", "source_fetch_timeout_seconds"),
    "default_fetch_interval_seconds": ("ingestion", "default_fetch_interval_seconds"),
    "prefilter_enabled": ("prefilter", "enabled"),
    "prefilter_duplicate_window_hours": ("prefilter", "duplicate_window_hours"),
    "prefilter_similarity_threshold": ("prefilter", "similarity_threshold"),
    "llm_policy_enabled": ("llm_policy", "enabled"),
    "llm_policy_min_content_chars_for_llm": ("llm_policy", "min_content_chars_for_llm"),
    "llm_policy_high_value_fields": ("llm_policy", "high_value_fields"),
    "llm_policy_low_value_fields": ("llm_policy", "low_value_fields"),
    "llm_policy_force_llm_fields": ("llm_policy", "force_llm_fields"),
    "llm_policy_skip_llm_fields": ("llm_policy", "skip_llm_fields"),
    "storage_mode": ("storage", "mode"),
    "llm_provider": ("llm", "provider"),
    "llm_api_key": ("llm", "api_key"),
    "llm_model": ("llm", "model"),
    "llm_base_url": ("llm", "base_url"),
    "llm_max_tokens": ("llm", "max_tokens"),
    "llm_temperature": ("llm", "temperature"),
    "llm_timeout_seconds": ("llm", "timeout_seconds"),
    "llm_article_excerpt_chars": ("llm", "article_excerpt_chars"),
    "llm_batch_max_items": ("llm", "batch_max_items"),
    "llm_batch_max_prompt_chars": ("llm", "batch_max_prompt_chars"),
    "llm_extra_body": ("llm", "extra_body"),
}


class StorageMode(str):
    """Payload storage mode."""

    METADATA_ONLY = "metadata_only"  # Store URL + title/summary only
    STANDARD = "standard"  # Above + extracted entities
    FULL = "full"  # Store raw payloads for replay


def config_path() -> Path:
    """Return the active TOML configuration path."""

    if override := os.environ.get(CONFIG_PATH_ENV):
        return Path(override).expanduser()
    return DEFAULT_CONFIG_PATH


def load_toml_config(path: Path | None = None) -> dict[str, Any]:
    """Load and flatten grouped TOML settings into Settings field names."""

    active_path = path or config_path()
    if not active_path.exists():
        return {}

    with active_path.open("rb") as config_file:
        raw_config = tomllib.load(config_file)

    flattened: dict[str, Any] = {}
    for field_name, (section_name, key_name) in _TOML_FIELD_PATHS.items():
        section = raw_config.get(section_name, {})
        if not isinstance(section, dict) or key_name not in section:
            continue
        value = section[key_name]
        if value is not None:
            flattened[field_name] = value
    return flattened


class TomlConfigSettingsSource(PydanticBaseSettingsSource):
    """Pydantic settings source backed by the central TOML config file."""

    def __init__(self, settings_cls: type[BaseSettings]) -> None:
        super().__init__(settings_cls)
        self._values = load_toml_config()

    def get_field_value(
        self,
        field: FieldInfo,
        field_name: str,
    ) -> tuple[Any, str, bool]:
        return self._values.get(field_name), field_name, False

    def __call__(self) -> dict[str, Any]:
        return {
            field_name: value
            for field_name, value in self._values.items()
            if field_name in self.settings_cls.model_fields
        }


class Settings(BaseSettings):
    """Runtime configuration for API, workers, storage, Redis, and ZeroMQ."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )

    app_name: str = "news-pulse"
    environment: str = "development"
    log_level: str = "INFO"

    database_url: str = Field(default="sqlite:///./data/news_pulse.db", alias="DATABASE_URL")
    redis_url: str = Field(default="redis://localhost:6379", alias="REDIS_URL")

    broker_transport: str = Field(default="redis", alias="BROKER_TRANSPORT")
    zmq_ingest_bind: str = Field(default="tcp://127.0.0.1:5555", alias="ZMQ_INGEST_BIND")
    zmq_events_bind: str = Field(default="tcp://127.0.0.1:5556", alias="ZMQ_EVENTS_BIND")
    zmq_tasks_bind: str = Field(default="tcp://127.0.0.1:5558", alias="ZMQ_TASKS_BIND")

    source_fetch_timeout_seconds: float = 5.0
    default_fetch_interval_seconds: int = 300
    prefilter_enabled: bool = True
    prefilter_duplicate_window_hours: int = 24
    prefilter_similarity_threshold: float = 0.62
    llm_policy_enabled: bool = True
    llm_policy_min_content_chars_for_llm: int = 40
    llm_policy_high_value_fields: list[str] = Field(
        default_factory=lambda: [
            "conflict_security",
            "politics",
            "economy",
            "health",
            "climate_disaster",
            "technology",
        ]
    )
    llm_policy_low_value_fields: list[str] = Field(default_factory=lambda: ["general"])
    llm_policy_force_llm_fields: list[str] = Field(default_factory=list)
    llm_policy_skip_llm_fields: list[str] = Field(default_factory=list)

    storage_mode: str = Field(default=StorageMode.METADATA_ONLY)

    llm_provider: str = Field(default="openai", alias="LLM_PROVIDER")
    llm_api_key: str = Field(default="", alias="LLM_API_KEY")
    llm_model: str = Field(default="gpt-4o-mini", alias="LLM_MODEL")
    llm_base_url: str | None = Field(default=None, alias="LLM_BASE_URL")
    llm_max_tokens: int = Field(default=500, alias="LLM_MAX_TOKENS")
    llm_temperature: float = Field(default=0.3, alias="LLM_TEMPERATURE")
    llm_timeout_seconds: float = Field(default=120.0, alias="LLM_TIMEOUT_SECONDS")
    llm_article_excerpt_chars: int = Field(default=900, alias="LLM_ARTICLE_EXCERPT_CHARS")
    llm_batch_max_items: int = Field(default=3, alias="LLM_BATCH_MAX_ITEMS")
    llm_batch_max_prompt_chars: int = Field(default=1800, alias="LLM_BATCH_MAX_PROMPT_CHARS")
    llm_extra_body: dict[str, Any] = Field(default_factory=dict)

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        return (
            init_settings,
            env_settings,
            dotenv_settings,
            TomlConfigSettingsSource(settings_cls),
            file_secret_settings,
        )


@lru_cache
def get_settings() -> Settings:
    """Return cached process settings."""

    return Settings()
