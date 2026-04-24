"""Raw payload storage implementations."""

from pathlib import Path

from news_pulse.ingestion.service import RawPayloadStore


class FileSystemRawPayloadStore(RawPayloadStore):
    """Store raw payloads on local disk.

    Use when STORAGE_MODE=full for replay/debug capabilities.
    """

    def __init__(self, root: str = "data/raw") -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def put(self, raw_item_id: str, payload: bytes, content_type: str) -> str:
        """Store payload and return storage URI."""
        suffix = self._suffix_for_content_type(content_type)
        path = self.root / f"{raw_item_id}{suffix}"
        path.write_bytes(payload)
        return str(path)

    def get(self, uri: str) -> bytes:
        """Retrieve payload by URI."""
        return Path(uri).read_bytes()

    def exists(self, uri: str) -> bool:
        """Check if payload exists."""
        return Path(uri).exists()

    def delete(self, uri: str) -> None:
        """Delete a payload."""
        path = Path(uri)
        if path.exists():
            path.unlink()

    def size(self, uri: str) -> int:
        """Get payload size in bytes."""
        path = Path(uri)
        return path.stat().st_size if path.exists() else 0

    @staticmethod
    def _suffix_for_content_type(content_type: str) -> str:
        """Get file suffix for content type."""
        if "json" in content_type:
            return ".json"
        if "xml" in content_type or "feedparser" in content_type:
            return ".feed"
        if "html" in content_type:
            return ".html"
        if "python" in content_type:
            return ".py"
        return ".bin"


class MemoryRawPayloadStore(RawPayloadStore):
    """In-memory storage for testing."""

    def __init__(self) -> None:
        self._store: dict[str, bytes] = {}
        self._content_types: dict[str, str] = {}

    def put(self, raw_item_id: str, payload: bytes, content_type: str) -> str:
        """Store payload in memory."""
        uri = f"memory://{raw_item_id}"
        self._store[uri] = payload
        self._content_types[uri] = content_type
        return uri

    def get(self, uri: str) -> bytes:
        """Retrieve payload from memory."""
        if uri not in self._store:
            raise FileNotFoundError(f"Payload not found: {uri}")
        return self._store[uri]

    def exists(self, uri: str) -> bool:
        """Check if payload exists."""
        return uri in self._store

    def delete(self, uri: str) -> None:
        """Delete a payload."""
        self._store.pop(uri, None)
        self._content_types.pop(uri, None)

    def content_type(self, uri: str) -> str | None:
        """Get content type for URI."""
        return self._content_types.get(uri)

    def clear(self) -> None:
        """Clear all stored payloads."""
        self._store.clear()
        self._content_types.clear()