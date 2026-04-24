"""Tests for rule validation tooling."""

from pathlib import Path

import pytest

from news_pulse.rules.validation import validate_rules_file


def test_validate_rules_file_accepts_all_rule_blocks(tmp_path: Path) -> None:
    rules_path = tmp_path / "rules.toml"
    rules_path.write_text(
        """
[[rules]]
id = "security"
name = "Security"
enabled = true

[rules.conditions]
topics = ["security"]

[[rules.delivery_channels]]
type = "wecom"
destination = "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=test"

[[digests]]
id = "daily"
name = "Daily"
enabled = true
schedule = "0 9 * * *"

[[audiences]]
id = "team"
name = "Team"

[[audiences.delivery_channels]]
type = "wecom"
destination = "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=test"

[[push_rules]]
id = "breaking"
name = "Breaking"
mode = "immediate"
priority = "breaking"
audiences = ["team"]

[push_rules.match]
topics = ["security"]
""".strip()
    )

    result = validate_rules_file(rules_path)

    assert result.rules == 1
    assert result.digests == 1
    assert result.audiences == 1
    assert result.push_rules == 1
    assert result.total == 4


def test_validate_rules_file_rejects_unknown_push_audience(tmp_path: Path) -> None:
    rules_path = tmp_path / "rules.toml"
    rules_path.write_text(
        """
[[push_rules]]
id = "breaking"
name = "Breaking"
audiences = ["missing"]
""".strip()
    )

    with pytest.raises(ValueError, match="Unknown push rule audiences"):
        validate_rules_file(rules_path)
