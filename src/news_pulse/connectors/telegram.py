"""Telegram connector for channel feeds."""

import json
import re
from datetime import UTC, datetime
from typing import Any

from bs4 import BeautifulSoup

from news_pulse.connectors.base import (
    BaseConnector,
    ConfigurationError,
    ConnectorRawItem,
    ConnectorRegistry,
    FetchResult,
)
from news_pulse.db.models import Source


@ConnectorRegistry.register("telegram")
class TelegramConnector(BaseConnector):
    """Fetch messages from Telegram channels via Bot API."""

    platform = "telegram"

    def validate_config(self, source: Source) -> None:
        if not self._channel_id(source):
            raise ConfigurationError("Telegram source requires channel_id, handle, or feed_url")

    async def fetch(self, source: Source, cursor: dict[str, object] | None = None) -> FetchResult:
        """Fetch messages from a Telegram channel."""
        self.validate_config(source)

        bot_token = source.config.get("bot_token")
        channel_id = self._channel_id(source)
        if not bot_token:
            return await self._fetch_public_preview(source, channel_id, cursor)

        limit = source.config.get("limit", 100)

        base_url = f"https://api.telegram.org/bot{bot_token}"

        client = await self._get_client()
        offset = cursor.get("next_offset", 0) if cursor else 0

        response = await client.get(
            f"{base_url}/getUpdates",
            params={
                "channel_chat_id": channel_id,
                "limit": limit,
                "offset": offset,
            },
        )
        if response.status_code != 200:
            return FetchResult(items=[], cursor=cursor or {}, warnings=["API error"])

        data = response.json()
        if not data.get("ok"):
            return FetchResult(
                items=[],
                cursor=cursor or {},
                warnings=[data.get("description", "Unknown error")],
            )

        fetched_at = datetime.now(UTC)
        updates = data.get("result", [])
        items: list[ConnectorRawItem] = []
        
        since_ts = cursor.get("since_timestamp") if cursor else None
        max_ts = since_ts

        for update in updates:
            message = update.get("message", {})
            if not message:
                continue

            # Handle timestamps
            date = message.get("date") # Unix timestamp
            if since_ts and date and date <= since_ts:
                continue
            
            if date and (max_ts is None or date > max_ts):
                max_ts = date

            text = message.get("text") or message.get("caption", "")
            if not text:
                continue

            msg_id = message.get("message_id")
            chat = message.get("chat", {})
            chat_title = chat.get("title", "")

            items.append(
                ConnectorRawItem(
                    external_id=str(msg_id),
                    url=f"https://t.me/{channel_id}/{msg_id}",
                    title=f"{chat_title}: {text[:100]}",
                    payload=json.dumps(message).encode("utf-8"),
                    payload_content_type="application/json",
                    fetched_at=fetched_at,
                    metadata={
                        "chat_id": channel_id,
                        "chat_title": chat_title,
                        "date": date,
                        "from": message.get("from"),
                    },
                )
            )

        next_offset = updates[-1].get("update_id", 0) + 1 if updates else offset
        new_cursor: dict[str, Any] = {
            "next_offset": next_offset,
            "since_timestamp": max_ts,
            "fetched_at": fetched_at.isoformat(),
            "count": len(items),
        }
        return FetchResult(items=items, cursor=new_cursor, warnings=[])

    async def _fetch_public_preview(
        self,
        source: Source,
        channel_id: str,
        cursor: dict[str, object] | None,
    ) -> FetchResult:
        """Fetch public Telegram channel posts from the static web preview."""

        client = await self._get_client()
        response = await client.get(
            f"https://t.me/s/{channel_id.lstrip('@')}",
            headers={
                "Accept": "text/html,application/xhtml+xml",
                "Accept-Language": "en-US,en;q=0.9",
            },
        )
        response.raise_for_status()

        soup = BeautifulSoup(response.text, "html.parser")
        fetched_at = datetime.now(UTC)
        items: list[ConnectorRawItem] = []
        
        since_ts = cursor.get("since_timestamp") if cursor else None
        max_ts = since_ts

        for message in soup.select(".tgme_widget_message"):
            post_id = message.get("data-post")
            text_el = message.select_one(".tgme_widget_message_text")
            time_el = message.select_one("time[datetime]")
            if not post_id or text_el is None:
                continue

            # Handle timestamps
            item_ts = None
            if time_el:
                dt_str = str(time_el.get("datetime"))
                try:
                    dt = datetime.fromisoformat(dt_str.replace("Z", "+00:00"))
                    item_ts = int(dt.timestamp())
                except ValueError:
                    pass
            
            if since_ts and item_ts and item_ts <= since_ts:
                continue
                
            if item_ts and (max_ts is None or item_ts > max_ts):
                max_ts = item_ts

            text = text_el.get_text("\n", strip=True)
            if not text:
                continue
            message_id = str(post_id).rsplit("/", 1)[-1]
            url = f"https://t.me/{channel_id.lstrip('@')}/{message_id}"
            items.append(
                ConnectorRawItem(
                    external_id=f"telegram:{post_id}",
                    url=url,
                    title=text[:120],
                    payload=json.dumps(
                        {
                            "post_id": post_id,
                            "text": text,
                            "url": url,
                            "published_at": time_el.get("datetime") if time_el else None,
                        }
                    ).encode("utf-8"),
                    payload_content_type="application/json",
                    fetched_at=fetched_at,
                    metadata={
                        "chat_id": channel_id,
                        "published_at": time_el.get("datetime") if time_el else None,
                        "fetch_mode": "public_preview",
                        "timestamp": item_ts,
                    },
                )
            )

        new_cursor: dict[str, Any] = {
            **(cursor or {}),
            "since_timestamp": max_ts,
            "fetched_at": fetched_at.isoformat(),
            "count": len(items),
        }
        return FetchResult(items=items, cursor=new_cursor, warnings=[])

    def _channel_id(self, source: Source) -> str:
        configured = source.config.get("channel_id")
        if isinstance(configured, str) and configured.strip():
            return configured.strip().lstrip("@")
        if source.handle:
            return source.handle.strip().lstrip("@")
        feed_url = source.feed_url or source.url or ""
        match = re.search(r"t\.me/(?:s/)?([^/?#]+)", feed_url)
        return match.group(1) if match else ""


@ConnectorRegistry.register("telegram-bot")
class TelegramBotConnector(TelegramConnector):
    """Alias for Telegram Bot connector."""

    platform = "telegram-bot"
