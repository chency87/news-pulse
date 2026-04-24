"""Normalization service."""

import json
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from news_pulse.db.base import new_id
from news_pulse.db.models import Article, RawItem, Region, VerificationStatus
from news_pulse.normalization.text import clean_article_text


def _parse_feed_entry(payload: bytes) -> dict[str, Any]:
    """Parse the python-feedparser entry dict from stored payload."""
    import ast
    import html

    try:
        raw_dict = json.loads(payload.decode("utf-8"))
    except json.JSONDecodeError:
        try:
            raw_dict = ast.literal_eval(payload.decode("utf-8"))
        except (SyntaxError, ValueError):
            return {}

    result: dict[str, Any] = {}

    if title := raw_dict.get("title"):
        result["title"] = html.unescape(title)

    content_value = None
    if "content" in raw_dict and raw_dict["content"]:
        content_value = raw_dict["content"]
        if isinstance(content_value, list) and content_value:
            content_value = content_value[0]
    elif "summary" in raw_dict:
        content_value = raw_dict.get("summary")

    if isinstance(content_value, dict):
        result["content"] = clean_article_text(content_value.get("value", ""))
    elif content_value:
        result["content"] = clean_article_text(content_value)

    result["url"] = raw_dict.get("link")

    if "published_parsed" in raw_dict and raw_dict["published_parsed"]:
        try:
            import time

            ts = time.mktime(tuple(raw_dict["published_parsed"]))
            result["published_at"] = datetime.fromtimestamp(ts, UTC)
        except (TypeError, ValueError):
            pass

    if "author" in raw_dict:
        result["authors"] = [raw_dict["author"]]
    elif "authors" in raw_dict and raw_dict["authors"]:
        result["authors"] = [a.get("name", "") for a in raw_dict["authors"] if a.get("name")]

    if "links" in raw_dict:
        media_urls = []
        for link in raw_dict["links"]:
            if isinstance(link, dict) and link.get("rel") == "enclosure":
                href = link.get("href")
                if href:
                    media_urls.append(href)
        if media_urls:
            result["media_urls"] = media_urls

    return result


class NormalizationService:
    """Convert RawItem payloads into canonical Article records."""

    def __init__(self, session_factory: Callable[[], Session] | Session) -> None:
        if isinstance(session_factory, Session):
            self.session_factory = lambda: session_factory
        else:
            self.session_factory = session_factory

    @classmethod
    def create(cls, session_factory: Callable[[], Session]) -> "NormalizationService":
        """Factory: create service."""
        return cls(session_factory=session_factory)

    def normalize_raw_item(self, raw_item_id: str) -> str:
        """Normalize one raw item and return the created article ID."""
        with self.session_factory() as session:
            raw_item = session.get(RawItem, raw_item_id)
            if raw_item is None:
                raise ValueError(f"RawItem not found: {raw_item_id}")

            payload_storage_uri = raw_item.payload_storage_uri
            payload_content_type = raw_item.payload_content_type
            source_id = raw_item.source_id
            raw_url = raw_item.url
            fetched_at = raw_item.fetched_at

        payload_path = Path(payload_storage_uri)
        if not payload_path.exists():
            raise ValueError(f"Raw payload not found: {payload_storage_uri}")

        payload = payload_path.read_bytes()

        if payload_content_type == "application/python-feedparser-entry":
            parsed = _parse_feed_entry(payload)
        else:
            parsed = {}

        title = parsed.get("title", "Untitled")
        if not title:
            return ""

        content = parsed.get("content", "")
        url = parsed.get("url") or raw_url
        canonical_url = self._resolve_canonical_url(url)
        published_at = parsed.get("published_at")
        language = self._detect_language(content)
        authors = parsed.get("authors", [])
        media_urls = parsed.get("media_urls", [])

        with self.session_factory() as session:
            existing = self._find_existing_article_session(session, source_id, canonical_url)
            if existing:
                return existing.id

            article = Article(
                id=new_id(),
                raw_item_id=raw_item_id,
                source_id=source_id,
                title=title,
                content=content,
                url=url,
                canonical_url=canonical_url,
                published_at=published_at,
                fetched_at=fetched_at,
                language=language,
                region=Region.ALL.value,
                authors=authors,
                media_urls=media_urls,
                verification_status=VerificationStatus.UNVERIFIED.value,
                extraction_warnings=[],
            )
            session.add(article)
            session.commit()
            return article.id

    def _resolve_canonical_url(self, url: str | None) -> str | None:
        if not url:
            return None
        return url.split("?")[0].split("#")[0]

    def _detect_language(self, text: str) -> str | None:
        if not text:
            return None
        try:
            from langdetect import detect  # type: ignore[import-untyped]

            return str(detect(text))
        except Exception:
            pass
        return None

    def _find_existing_article_session(self, session: Session, source_id: str, canonical_url: str | None) -> Article | None:
        if not canonical_url:
            return None
        stmt = select(Article).where(
            Article.source_id == source_id,
            Article.canonical_url == canonical_url,
        )
        return session.execute(stmt).scalar_one_or_none()
