"""Validate synced rule TOML without mutating the application database."""

import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import news_pulse.db.models  # noqa: F401
from news_pulse.alerts.service import AlertRuleEngine
from news_pulse.db.base import Base
from news_pulse.digest.service import DigestService
from news_pulse.push_policy.service import PushPolicyEngine


@dataclass(frozen=True)
class RuleValidationResult:
    """Summary of a rule validation run."""

    rules: int
    digests: int
    audiences: int
    push_rules: int

    @property
    def total(self) -> int:
        return self.rules + self.digests + self.audiences + self.push_rules


def load_rules_toml(path: str | Path) -> dict[str, Any]:
    """Load a TOML rule file."""

    config_path = Path(path)
    if not config_path.exists():
        raise FileNotFoundError(f"Rule file not found: {config_path}")
    with config_path.open("rb") as config_file:
        data = tomllib.load(config_file)
    if not isinstance(data, dict):
        raise ValueError("Rule file must contain a TOML table")
    return data


def validate_rules_data(data: dict[str, Any]) -> RuleValidationResult:
    """Validate rule data in an isolated in-memory database."""

    rules_spec = _list_table(data, "rules")
    digests_spec = _list_table(data, "digests")
    audiences_spec = _list_table(data, "audiences")
    push_rules_spec = _list_table(data, "push_rules")
    if not rules_spec and not digests_spec and not audiences_spec and not push_rules_spec:
        raise ValueError("No alert, digest, audience, or push policy rules found")

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    with Session() as session:
        if rules_spec:
            AlertRuleEngine(session).sync_rules(rules_spec)
        if digests_spec:
            DigestService(session).sync_rules(digests_spec)
        if audiences_spec or push_rules_spec:
            PushPolicyEngine(session).sync(push_rules_spec, audiences_spec)

    return RuleValidationResult(
        rules=len(rules_spec),
        digests=len(digests_spec),
        audiences=len(audiences_spec),
        push_rules=len(push_rules_spec),
    )


def validate_rules_file(path: str | Path) -> RuleValidationResult:
    """Load and validate a TOML rule file."""

    return validate_rules_data(load_rules_toml(path))


def _list_table(data: dict[str, Any], key: str) -> list[dict[str, Any]]:
    value = data.get(key, [])
    if not isinstance(value, list):
        raise ValueError(f"{key} must be a list of TOML tables")
    if not all(isinstance(item, dict) for item in value):
        raise ValueError(f"{key} must contain only TOML tables")
    return value
