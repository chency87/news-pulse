"""Text cleanup helpers for normalized article content."""

from __future__ import annotations

import html
import re


def clean_article_text(value: object) -> str:
    """Normalize article text and collapse common repeated feed boilerplate."""

    if value is None:
        return ""

    text = html.unescape(str(value))
    if "<" in text and ">" in text:
        try:
            from bs4 import BeautifulSoup

            text = BeautifulSoup(text, "html.parser").get_text("\n")
        except Exception:
            text = re.sub(r"<[^>]+>", " ", text)

    lines = [re.sub(r"\s+", " ", line).strip() for line in text.splitlines()]
    text = "\n".join(_dedupe_ordered(lines, min_chars=24))
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    text = _dedupe_adjacent_sentences(text)
    return text.strip()


def _dedupe_ordered(lines: list[str], min_chars: int) -> list[str]:
    seen: set[str] = set()
    cleaned: list[str] = []
    for line in lines:
        if not line:
            continue
        key = line.casefold()
        if len(line) >= min_chars and key in seen:
            continue
        seen.add(key)
        cleaned.append(line)
    return cleaned


def _dedupe_adjacent_sentences(text: str) -> str:
    parts = re.split(r"(?<=[.!?])\s+", text)
    cleaned: list[str] = []
    previous = ""
    for part in parts:
        sentence = part.strip()
        if not sentence:
            continue
        key = sentence.casefold()
        if len(sentence) >= 24 and key == previous:
            continue
        cleaned.append(sentence)
        previous = key
    return " ".join(cleaned)
