"""Startup bootstrap helpers for the end-to-end local runtime."""

from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import func, select

from news_pulse.alerts.service import AlertRuleEngine
from news_pulse.db.models import Source
from news_pulse.db.session import get_session
from news_pulse.digest.service import DigestService
from news_pulse.push_policy.service import PushPolicyEngine
from news_pulse.rules.validation import load_rules_toml, validate_rules_data


@dataclass(frozen=True)
class RuntimeBootstrapResult:
    """Summary of startup bootstrap work."""

    migrated: bool
    rules_synced: bool
    enabled_sources: int
    total_sources: int = 0
    alerts: int = 0
    digests: int = 0
    audiences: int = 0
    push_rules: int = 0


def bootstrap_runtime(
    rules_path: str = "news_pulse_rules.toml",
    sync_rules: bool = True,
    migrate: bool = False,
) -> RuntimeBootstrapResult:
    """Prepare runtime dependencies before starting the automated system."""

    migrated = False
    if migrate:
        run_migrations()
        migrated = True

    alerts = digests = audiences = push_rules = 0
    if sync_rules:
        validation = validate_rules_data(load_rules_toml(rules_path))
        _sync_rules(rules_path)
        alerts = validation.rules
        digests = validation.digests
        audiences = validation.audiences
        push_rules = validation.push_rules

    with get_session() as session:
        enabled_sources = session.execute(
            select(func.count(Source.id)).where(Source.enabled)
        ).scalar() or 0
        total_sources = session.execute(select(func.count(Source.id))).scalar() or 0

    return RuntimeBootstrapResult(
        migrated=migrated,
        rules_synced=sync_rules,
        enabled_sources=enabled_sources,
        total_sources=total_sources,
        alerts=alerts,
        digests=digests,
        audiences=audiences,
        push_rules=push_rules,
    )


def run_migrations() -> None:
    """Run Alembic migrations if project migration config is available."""

    alembic_ini = Path("alembic.ini")
    if not alembic_ini.exists():
        from news_pulse.db.session import init_db

        init_db()
        return

    from alembic import command
    from alembic.config import Config

    command.upgrade(Config(str(alembic_ini)), "head")


def _sync_rules(rules_path: str) -> None:
    data = load_rules_toml(rules_path)
    rules_spec = data.get("rules", [])
    digests_spec = data.get("digests", [])
    audiences_spec = data.get("audiences", [])
    push_rules_spec = data.get("push_rules", [])

    with get_session() as session:
        if rules_spec:
            AlertRuleEngine(session).sync_rules(rules_spec)
        if digests_spec:
            DigestService(session).sync_rules(digests_spec)
        if audiences_spec or push_rules_spec:
            PushPolicyEngine(session).sync(push_rules_spec, audiences_spec)
