"""Lightweight payload store - stores metadata only, fetches on-demand."""

import ast
import html
import json
from datetime import datetime
from pathlib import Path
from typing import Any

from news_pulse.ingestion.service import RawPayloadStore
from news_pulse.normalization.text import clean_article_text


class MetadataOnlyPayloadStore(RawPayloadStore):
    """Store article metadata without raw payloads.

    For most OSINT workflows, we only need:
    - URL (for reference/linking)
    - Title/Summary (for display in alerts)
    - Basic metadata (published time, source)

    Raw content is only fetched on-demand for deep analysis.
    """

    def __init__(self, cache_dir: str = "data/metadata") -> None:
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)

    def put(self, raw_item_id: str, payload: bytes, content_type: str) -> str:
        """Extract metadata and store JSON, discard raw content."""
        metadata = self._extract_metadata(payload, content_type)
        metadata["id"] = raw_item_id
        metadata["stored_at"] = datetime.now().isoformat()

        cache_file = self.cache_dir / f"{raw_item_id}.json"
        cache_file.write_text(json.dumps(metadata))
        return str(cache_file)

    def get(self, uri: str) -> bytes:
        """Get stored metadata."""
        return Path(uri).read_bytes()

    def exists(self, uri: str) -> bool:
        """Check if metadata exists."""
        return Path(uri).exists()

    def delete(self, uri: str) -> None:
        """Delete metadata."""
        Path(uri).unlink(missing_ok=True)

    def _extract_metadata(self, payload: bytes, content_type: str) -> dict[str, Any]:
        """Extract displayable metadata from raw payload."""
        result: dict[str, Any] = {
            "content_type": content_type,
            "size_bytes": len(payload),
        }

        if "feedparser" in content_type:
            try:
                entry = json.loads(payload.decode("utf-8"))
            except json.JSONDecodeError:
                try:
                    entry = ast.literal_eval(payload.decode("utf-8"))
                except (SyntaxError, ValueError):
                    entry = {}
            if entry:
                result["title"] = html.unescape(entry.get("title", ""))
                result["link"] = entry.get("link", "")
                result["summary"] = clean_article_text(entry.get("summary", ""))[:500]
        elif content_type == "text/html":
            result["title"] = self._extract_html_title(payload)
        elif content_type == "application/json":
            try:
                data = json.loads(payload)
                result["title"] = data.get("title", "")
                result["link"] = data.get("link", "")
            except Exception:
                pass

        return result

    def _extract_html_title(self, payload: bytes) -> str:
        """Extract title from HTML."""
        import re

        match = re.search(r"<title[^>]*>([^<]+)</title>", payload.decode("utf-8", errors="ignore"))
        return match.group(1) if match else ""


class StandardPayloadStore(RawPayloadStore):
    """Standard store: metadata + extracted entities for alerting.

    Stores: URL, title, summary, extracted topics
    Recommended for basic alerting workflows.
    """

    def __init__(self, cache_dir: str = "data/cache") -> None:
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)

    def put(self, raw_item_id: str, payload: bytes, content_type: str) -> str:
        """Store metadata with basic enrichment."""
        metadata = {
            "id": raw_item_id,
            "content_type": content_type,
            "stored_at": datetime.now().isoformat(),
        }

        if "feedparser" in content_type:
            try:
                entry = ast.literal_eval(payload.decode("utf-8"))
                metadata["title"] = html.unescape(entry.get("title", ""))
                metadata["link"] = entry.get("link", "")
                metadata["summary"] = clean_article_text(entry.get("summary", ""))[:500]
            except Exception:
                pass

        cache_file = self.cache_dir / f"{raw_item_id}.json"
        cache_file.write_text(json.dumps(metadata))
        return str(cache_file)

    def get(self, uri: str) -> bytes:
        return Path(uri).read_bytes()

    def exists(self, uri: str) -> bool:
        return Path(uri).exists()

    def delete(self, uri: str) -> None:
        Path(uri).unlink(missing_ok=True)


def create_payload_store(mode: str = "metadata_only") -> RawPayloadStore:
    """Factory to create payload store based on storage mode.

    Args:
        mode: "metadata_only", "standard", or "full"

    Returns:
        RawPayloadStore implementation
    """
    if mode == "metadata_only":
        return MetadataOnlyPayloadStore()
    elif mode == "standard":
        return StandardPayloadStore()
    elif mode == "full":
        from news_pulse.ingestion.payload_store import FileSystemRawPayloadStore

        return FileSystemRawPayloadStore()
    else:
        raise ValueError(f"Unknown storage mode: {mode}")
