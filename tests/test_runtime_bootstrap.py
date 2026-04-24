from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy.orm import Session

from news_pulse.db.models import AlertRule, Source
from news_pulse.runtime import bootstrap as bootstrap_module
from news_pulse.runtime.bootstrap import bootstrap_runtime


def test_bootstrap_runtime_syncs_rules_and_reports_sources(
    db_session: Session,
    tmp_path,
    monkeypatch,
) -> None:
    rules_path = tmp_path / "rules.toml"
    rules_path.write_text(
        """
[[rules]]
id = "wecom-test"
name = "WeCom Test"
enabled = true

[rules.conditions]
topics = ["security"]

[[rules.delivery_channels]]
type = "webhook"
destination = "https://example.test/webhook"
""",
        encoding="utf-8",
    )
    db_session.add(
        Source(
            name="Runtime Source",
            platform="rss",
            source_type="news-org",
            feed_url="https://example.test/feed.xml",
            enabled=True,
        )
    )
    db_session.commit()

    @contextmanager
    def session_factory() -> Iterator[Session]:
        yield db_session

    monkeypatch.setattr(bootstrap_module, "get_session", session_factory)

    result = bootstrap_runtime(str(rules_path), sync_rules=True, migrate=False)

    assert result.rules_synced is True
    assert result.enabled_sources == 1
    assert result.total_sources == 1
    assert result.alerts == 1
    assert db_session.get(AlertRule, "wecom-test") is not None
