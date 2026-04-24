"""Source catalog loading and sync helpers."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from sqlalchemy.orm import Session

from news_pulse.connectors.base import ConnectorRegistry
from news_pulse.db.models import FetchTier, Region, Source, SourceType

DEFAULT_SOURCE_CATALOG = files("news_pulse.data").joinpath("news_alert_sources.json")
CATALOG_NAME = "news-alert"


@dataclass(frozen=True)
class SourceCatalogSyncResult:
    """Result of syncing a source catalog into the database."""

    added: int
    updated: int
    skipped: int
    total: int


def load_source_catalog(path: str | Path | None = None) -> list[dict[str, Any]]:
    """Load a source catalog JSON file."""

    catalog_path = Path(path) if path is not None else DEFAULT_SOURCE_CATALOG
    with catalog_path.open("r", encoding="utf-8") as f:
        data = json.load(f)
    sources = data.get("sources", [])
    if not isinstance(sources, list):
        raise ValueError("Source catalog must contain a 'sources' list")
    return [entry for entry in sources if isinstance(entry, dict)]


def adapt_catalog_entry(entry: dict[str, Any], enabled: bool = True) -> dict[str, Any]:
    """Adapt one news-alert source entry to News Pulse's Source model fields."""

    source_id = _required_string(entry, "id")
    platform = _required_string(entry, "platform")
    source_type = _required_string(entry, "source_type")
    fetch_tier = _required_string(entry, "fetch_tier")
    region = _required_string(entry, "region")

    _validate_choice(platform, ConnectorRegistry.list_platforms(), "platform")
    _validate_choice(source_type, [item.value for item in SourceType], "source_type")
    _validate_choice(fetch_tier, [item.value for item in FetchTier], "fetch_tier")
    _validate_choice(region, [item.value for item in Region], "region")

    feed_url = _optional_string(entry.get("feed_url"))
    url = _optional_string(entry.get("url"))
    handle = _normalize_handle(platform, _optional_string(entry.get("handle")), feed_url, url)
    config = _platform_config(platform, source_id, feed_url, url, handle, entry)

    return {
        "id": source_id,
        "name": _required_string(entry, "name"),
        "platform": platform,
        "source_type": source_type,
        "fetch_tier": fetch_tier,
        "region": region,
        "confidence": int(entry.get("confidence") or 50),
        "url": url,
        "handle": handle,
        "feed_url": feed_url,
        "baseline_posts_per_day": _optional_float(entry.get("baseline_posts_per_day")),
        "tags": list(entry.get("tags") or []),
        "config": config,
        "enabled": enabled,
    }


def sync_source_catalog(
    session: Session,
    path: str | Path | None = None,
    *,
    enabled: bool = False,
) -> SourceCatalogSyncResult:
    """Upsert all sources from a catalog into the database."""

    entries = load_source_catalog(path)
    added = 0
    updated = 0
    skipped = 0

    for entry in entries:
        spec = adapt_catalog_entry(entry, enabled=enabled)
        source = session.get(Source, spec["id"])
        if source is None:
            source = Source(**spec)
            session.add(source)
            added += 1
            continue

        changed = False
        for field, value in spec.items():
            if getattr(source, field) != value:
                setattr(source, field, value)
                changed = True
        if changed:
            updated += 1
        else:
            skipped += 1

    session.commit()
    return SourceCatalogSyncResult(
        added=added,
        updated=updated,
        skipped=skipped,
        total=len(entries),
    )


def _required_string(entry: dict[str, Any], key: str) -> str:
    value = entry.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Catalog source requires non-empty {key}")
    return value.strip()


def _optional_string(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    stripped = value.strip()
    return stripped or None


def _optional_float(value: Any) -> float | None:
    if value is None:
        return None
    return float(value)


def _validate_choice(value: str, valid: list[str], field: str) -> None:
    if value not in valid:
        raise ValueError(f"Invalid catalog {field}: {value}. Valid values: {valid}")


def _normalize_handle(
    platform: str,
    handle: str | None,
    feed_url: str | None,
    url: str | None,
) -> str | None:
    if platform == "bluesky":
        value = handle or _match_first(feed_url, r"bsky\.app/profile/([^/?#]+)")
        return value.lstrip("@") if value else None
    if platform == "telegram":
        value = handle or _match_first(feed_url, r"t\.me/(?:s/)?([^/?#]+)")
        return value.lstrip("@") if value else None
    if platform == "mastodon":
        parsed = _mastodon_parts(feed_url or url)
        if parsed:
            return parsed[0]
        return handle.lstrip("@") if handle else None
    if platform == "youtube":
        return handle.lstrip("@") if handle else None
    return handle


def _platform_config(
    platform: str,
    source_id: str,
    feed_url: str | None,
    url: str | None,
    handle: str | None,
    entry: dict[str, Any],
) -> dict[str, Any]:
    config: dict[str, Any] = {
        "catalog": CATALOG_NAME,
        "news_alert_source_id": source_id,
    }
    if measured_at := _optional_string(entry.get("baseline_measured_at")):
        config["baseline_measured_at"] = measured_at
    if estimated_ppd := _optional_float(entry.get("estimated_posts_per_day")):
        config["estimated_posts_per_day"] = estimated_ppd
    if estimated_at := _optional_string(entry.get("estimated_at")):
        config["estimated_at"] = estimated_at

    if platform == "bluesky":
        config.update(
            {
                "pds_url": "https://public.api.bsky.app",
                "feed_type": "author",
                "limit": 20,
            }
        )
    elif platform == "telegram" and handle:
        config.update({"channel_id": handle, "public_feed_url": feed_url, "limit": 20})
    elif platform == "reddit":
        config.update({"instance_url": "https://www.reddit.com", "user_agent": "NewsPulse/1.0"})
    elif platform == "mastodon":
        parsed = _mastodon_parts(feed_url or url)
        if parsed:
            _, instance = parsed
            config["instance_url"] = f"https://{instance}"
            config["limit"] = 20
    elif platform == "youtube":
        channel_id = _youtube_channel_id(feed_url)
        if channel_id:
            config["channel_id"] = channel_id
        config["max_results"] = 10

    return config


def _match_first(value: str | None, pattern: str) -> str | None:
    if not value:
        return None
    match = re.search(pattern, value)
    return match.group(1) if match else None


def _mastodon_parts(value: str | None) -> tuple[str, str] | None:
    if not value:
        return None
    url_match = re.search(r"https?://([^/]+)/@([^/?#]+)", value)
    if url_match:
        return url_match.group(2), url_match.group(1)
    handle_match = re.search(r"@?([^@\s/]+)@([^/\s]+)", value)
    if handle_match:
        return handle_match.group(1), handle_match.group(2)
    return None


def _youtube_channel_id(feed_url: str | None) -> str | None:
    if not feed_url:
        return None
    query = parse_qs(urlparse(feed_url).query)
    values = query.get("channel_id")
    return values[0] if values else None
