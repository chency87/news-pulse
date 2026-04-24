"""Connectors package.

All connectors are auto-registered via the ConnectorRegistry decorator.
Import this package to register all available connectors.

Available platforms:
- rss: RSS/Atom feed fetcher
- web: Generic web page fetcher
- api: REST API endpoint fetcher
- bluesky / atproto: Bluesky (AT Protocol) connector
- telegram / telegram-bot: Telegram channel connector
- mastodon: Mastodon instance connector
- webhook: Inbound webhook receiver
- manual: Manual entry source
- reddit: Reddit subreddit/user fetcher
- youtube: YouTube channel fetcher
"""

# Import all connectors to register them
import news_pulse.connectors.api
import news_pulse.connectors.bluesky
import news_pulse.connectors.extra
import news_pulse.connectors.mastodon
import news_pulse.connectors.rss
import news_pulse.connectors.telegram
import news_pulse.connectors.web  # noqa: F401
from news_pulse.connectors.base import (
    BaseConnector,
    ConfigurationError,
    ConnectorError,
    ConnectorRawItem,
    ConnectorRegistry,
    FetchError,
    FetchResult,
)

__all__ = [
    "BaseConnector",
    "ConfigurationError",
    "ConnectorError",
    "ConnectorRawItem",
    "ConnectorRegistry",
    "FetchError",
    "FetchResult",
    "get_connector",
    "list_connectors",
]


def get_connector(platform: str) -> BaseConnector:
    """Get a connector for the given platform."""
    return ConnectorRegistry.get(platform)


def list_connectors() -> list[str]:
    """List all available platforms."""
    return ConnectorRegistry.list_platforms()