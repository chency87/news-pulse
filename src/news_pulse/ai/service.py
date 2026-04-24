"""AI/LLM integration for news summarization and analysis.

Supports multiple providers: OpenAI, Anthropic, Ollama (local), and OpenRouter.
"""

import json
import logging
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any

import httpx

from news_pulse.config import get_settings

logger = logging.getLogger(__name__)


@dataclass
class LLMResponse:
    """Response from LLM call."""

    content: str
    model: str
    usage: dict[str, int] | None = None
    raw_response: dict[str, Any] | None = None


class LLMError(Exception):
    """Error during LLM call."""

    pass


class LLMProvider(ABC):
    """Abstract base class for LLM providers."""

    @abstractmethod
    async def complete(self, prompt: str, system_prompt: str | None = None) -> LLMResponse:
        """Generate completion from prompt."""
        pass

    @abstractmethod
    def is_available(self) -> bool:
        """Check if provider is configured and available."""
        pass


class OpenAIProvider(LLMProvider):
    """OpenAI API provider (GPT-4, GPT-4o, etc.)."""

    def __init__(
        self,
        api_key: str,
        model: str,
        base_url: str | None = None,
        extra_body: dict[str, Any] | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        **kwargs: Any,
    ) -> None:
        self.api_key = api_key
        self.model = model
        self.base_url = self._normalize_base_url(base_url or "https://api.openai.com/v1")
        self.extra_body = extra_body or {}
        self.transport = transport
        self.max_tokens = kwargs.get("max_tokens", 500)
        self.temperature = kwargs.get("temperature", 0.3)
        self.timeout = kwargs.get("timeout", 30.0)

    async def complete(self, prompt: str, system_prompt: str | None = None) -> LLMResponse:
        messages = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": prompt})

        body: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "max_tokens": self.max_tokens,
            "temperature": self.temperature,
        }
        # if self.extra_body:
        #     body['uag_option'] = self.extra_body
        body.update(self.extra_body)

        request_url = f"{self.base_url}/chat/completions"
        logger.info(
            "Calling OpenAI-compatible LLM endpoint url=%s model=%s extra_body_keys=%s",
            request_url,
            self.model,
            sorted(self.extra_body.keys()),
        )
        async with httpx.AsyncClient(timeout=self.timeout, transport=self.transport) as client:
            try:
                response = await client.post(
                    request_url,
                    headers={
                        "Authorization": f"Bearer {self.api_key}",
                        "Content-Type": "application/json",
                    },
                    json=body,
                )
            except httpx.TimeoutException as exc:
                logger.error(
                    "OpenAI-compatible LLM endpoint timed out url=%s model=%s "
                    "timeout_seconds=%s error_type=%s",
                    request_url,
                    self.model,
                    self.timeout,
                    type(exc).__name__,
                )
                raise
            logger.info(
                "OpenAI-compatible LLM endpoint responded status_code=%s model=%s",
                response.status_code,
                self.model,
            )
            if response.status_code != 200:
                logger.error(
                    "LLM request failed with status %s: %s",
                    response.status_code,
                    response.text,
                )
            response.raise_for_status()
            data = response.json()

        return LLMResponse(
            content=data["choices"][0]["message"]["content"],
            model=data.get("model", self.model),
            usage=data.get("usage"),
            raw_response=data,
        )

    def is_available(self) -> bool:
        return bool(self.api_key and self.api_key.strip())

    @staticmethod
    def _normalize_base_url(base_url: str) -> str:
        if not base_url.startswith(("http://", "https://")):
            base_url = f"http://{base_url}"
        return base_url.rstrip("/")


class AnthropicProvider(LLMProvider):
    """Anthropic API provider (Claude)."""

    def __init__(self, api_key: str, model: str = "claude-3-haiku-20240307", **kwargs):
        self.api_key = api_key
        self.model = model
        self.max_tokens = kwargs.get("max_tokens", 500)
        self.temperature = kwargs.get("temperature", 0.3)
        self.timeout = kwargs.get("timeout", 30.0)

    async def complete(self, prompt: str, system_prompt: str | None = None) -> LLMResponse:
        headers = {
            "x-api-key": self.api_key,
            "Content-Type": "application/json",
            "anthropic-version": "2023-06-01",
        }

        body = {
            "model": self.model,
            "max_tokens": self.max_tokens,
            "temperature": self.temperature,
            "messages": [],
        }

        if system_prompt:
            body["system"] = system_prompt
        body["messages"].append({"role": "user", "content": prompt})

        async with httpx.AsyncClient(timeout=self.timeout) as client:
            response = await client.post(
                "https://api.anthropic.com/v1/messages",
                headers=headers,
                json=body,
            )
            response.raise_for_status()
            data = response.json()

        return LLMResponse(
            content=data["content"][0]["text"],
            model=data.get("model", self.model),
            usage=data.get("usage"),
            raw_response=data,
        )

    def is_available(self) -> bool:
        return bool(self.api_key and self.api_key.strip())


class OllamaProvider(LLMProvider):
    """Ollama local LLM provider."""

    def __init__(self, base_url: str = "http://localhost:11434", model: str = "llama3", **kwargs):
        self.base_url = base_url
        self.model = model
        self.timeout = kwargs.get("timeout", 60.0)

    async def complete(self, prompt: str, system_prompt: str | None = None) -> LLMResponse:
        body = {
            "model": self.model,
            "prompt": f"{system_prompt}\n\n{prompt}" if system_prompt else prompt,
            "stream": False,
        }

        async with httpx.AsyncClient(timeout=self.timeout) as client:
            response = await client.post(f"{self.base_url}/api/generate", json=body)
            response.raise_for_status()
            data = response.json()

        return LLMResponse(
            content=data.get("response", ""),
            model=self.model,
            raw_response=data,
        )

    def is_available(self) -> bool:
        return self.check_connection()

    def check_connection(self) -> bool:
        """Check if Ollama is running."""
        try:
            import asyncio

            async def _check():
                async with httpx.AsyncClient(timeout=5.0) as client:
                    r = await client.get(f"{self.base_url}/api/tags")
                    return r.status_code == 200

            return asyncio.run(_check())
        except Exception:
            return False


class LlamaCppProvider(LLMProvider):
    """Llama.cpp local LLM provider (OpenAI-compatible server)."""

    def __init__(
        self,
        base_url: str = "http://localhost:8080",
        model: str = "",
        **kwargs: Any,
    ) -> None:
        self.base_url = self._normalize_base_url(base_url)
        self.model = model
        self.transport = kwargs.get("transport")
        self.max_tokens = kwargs.get("max_tokens", 500)
        self.temperature = kwargs.get("temperature", 0.3)
        self.timeout = kwargs.get("timeout", 60.0)

    async def complete(self, prompt: str, system_prompt: str | None = None) -> LLMResponse:
        prompt_parts = []
        if system_prompt:
            prompt_parts.append(system_prompt.strip())
        prompt_parts.append(prompt.strip())

        body = {
            "prompt": "\n\n".join(part for part in prompt_parts if part),
            "max_tokens": self.max_tokens,
            "temperature": self.temperature,
        }
        if self.model:
            body["model"] = self.model

        async with httpx.AsyncClient(
            timeout=self.timeout,
            transport=self.transport,
        ) as client:
            try:
                response = await client.post(
                    f"{self.base_url}/v1/completions",
                    json=body,
                )
                response.raise_for_status()
            except httpx.HTTPStatusError as exc:
                response_text = exc.response.text[:1000]
                raise LLMError(
                    "llama.cpp completion failed "
                    f"({exc.response.status_code} {exc.response.reason_phrase}) "
                    f"for {exc.request.url}: {response_text}"
                ) from exc
            data = response.json()

        choice = data["choices"][0]
        content = choice.get("text")
        if content is None and isinstance(choice.get("message"), dict):
            content = choice["message"].get("content")

        return LLMResponse(
            content=content or "",
            model=data.get("model", "llamacpp"),
            usage=data.get("usage"),
            raw_response=data,
        )


    def is_available(self) -> bool:
        try:
            with httpx.Client(timeout=1.0) as client:
                response = client.get(f"{self.base_url}/health")
                if response.status_code < 500:
                    return True
        except Exception:
            pass

        try:
            with httpx.Client(timeout=1.0) as client:
                response = client.get(f"{self.base_url}/v1/models")
                return response.status_code == 200
        except Exception:
            return False

    @staticmethod
    def _normalize_base_url(base_url: str) -> str:
        if not base_url.startswith(("http://", "https://")):
            base_url = f"http://{base_url}"
        return base_url.rstrip("/")


class OpenRouterProvider(LLMProvider):
    """OpenRouter (unified API for many LLMs)."""

    def __init__(self, api_key: str, model: str = "openai/gpt-4o-mini", **kwargs):
        self.api_key = api_key
        self.model = model
        self.max_tokens = kwargs.get("max_tokens", 500)
        self.temperature = kwargs.get("temperature", 0.3)
        self.timeout = kwargs.get("timeout", 30.0)

    async def complete(self, prompt: str, system_prompt: str | None = None) -> LLMResponse:
        messages = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": prompt})

        async with httpx.AsyncClient(timeout=self.timeout) as client:
            response = await client.post(
                "https://openrouter.ai/api/v1/chat/completions",
                headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "Content-Type": "application/json",
                    "HTTP-Referer": "https://newspulse.ai",
                    "X-Title": "NewsPulse",
                },
                json={
                    "model": self.model,
                    "messages": messages,
                    "max_tokens": self.max_tokens,
                    "temperature": self.temperature,
                },
            )
            response.raise_for_status()
            data = response.json()

        return LLMResponse(
            content=data["choices"][0]["message"]["content"],
            model=data.get("model", self.model),
            usage=data.get("usage"),
            raw_response=data,
        )

    def is_available(self) -> bool:
        return bool(self.api_key and self.api_key.strip())


def strip_json_markdown(text: str) -> str:
    """Remove ```json ... ``` or ``` ... ``` markdown wrapping from a string."""
    text = text.strip()
    if text.startswith("```"):
        # Remove starting ```json or ```
        if text.startswith("```json"):
            text = text[7:]
        else:
            text = text[3:]
        # Remove ending ```
        if text.endswith("```"):
            text = text[:-3]
    return text.strip()


def _coerce_summary_value(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    if isinstance(value, dict):
        summary = value.get("summary")
        if isinstance(summary, str) and summary.strip():
            return summary.strip()
    return None


def _parse_line_summary_response(content: str, expected_ids: set[str]) -> dict[str, str]:
    """Parse local-LLM fallback text only when article IDs are explicit."""

    result: dict[str, str] = {}
    for raw_line in content.splitlines():
        line = raw_line.strip().lstrip("-*0123456789. ")
        if not line:
            continue
        for article_id in sorted(expected_ids, key=len, reverse=True):
            match = re.search(rf"(^|[^A-Za-z0-9_-]){re.escape(article_id)}([^A-Za-z0-9_-]|$)", line)
            if match is None:
                continue
            after_id = line[match.end() :]
            summary = after_id.lstrip(" :-\t").strip()
            if summary:
                result[article_id] = summary
            break
    return result


def parse_batch_summary_response(content: str, expected_ids: set[str]) -> dict[str, str]:
    """Parse batch summaries while only accepting known article IDs."""

    cleaned = strip_json_markdown(content)
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError:
        return _parse_line_summary_response(cleaned, expected_ids)

    result: dict[str, str] = {}
    if isinstance(parsed, dict):
        summaries = parsed.get("summaries")
        if isinstance(summaries, list):
            iterable = summaries
        elif "id" in parsed and "summary" in parsed:
            iterable = [parsed]
        else:
            for key, value in parsed.items():
                if key not in expected_ids:
                    continue
                summary = _coerce_summary_value(value)
                if summary:
                    result[key] = summary
            return result
    elif isinstance(parsed, list):
        iterable = parsed
    else:
        return result

    for item in iterable:
        if not isinstance(item, dict):
            continue
        article_id = item.get("id")
        if article_id not in expected_ids:
            continue
        summary = _coerce_summary_value(item)
        if summary:
            result[article_id] = summary
    return result


def parse_delivery_translation_response(content: str) -> dict[str, str]:
    """Parse delivery translation output without guessing missing fields."""

    cleaned = strip_json_markdown(content)
    if not cleaned:
        raise LLMError("LLM returned an empty delivery translation")

    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError:
        parsed = None

    if isinstance(parsed, dict):
        title = parsed.get("title")
        summary = parsed.get("summary")
        if isinstance(title, str) and isinstance(summary, str):
            return {"title": title, "summary": summary}

    fields: dict[str, str] = {}
    current_key: str | None = None
    for raw_line in cleaned.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        lower = line.casefold()
        if lower.startswith("title:"):
            current_key = "title"
            fields[current_key] = line.split(":", 1)[1].strip()
            continue
        if lower.startswith("summary:"):
            current_key = "summary"
            fields[current_key] = line.split(":", 1)[1].strip()
            continue
        if current_key:
            fields[current_key] = f"{fields[current_key]}\n{line}".strip()

    if "title" in fields and "summary" in fields:
        return {"title": fields["title"], "summary": fields["summary"]}

    raise LLMError(f"Failed to parse translated delivery output: {cleaned[:500]}")


class LLMService:
    """Service for LLM operations."""

    SYSTEM_PROMPTS = {
        "summarize": (
            "You are a news analyst. Provide a concise summary of the following "
            "news article(s). Focus on the key facts, who, what, when, where, and why."
        ),
        "summarize_batch": (
            "You are a news analyst. Summarize each provided news item separately. "
            "Focus on key facts: who, what, when, where, and why. Preserve uncertainty "
            "and do not add facts. Return strict JSON with key summaries, an array of "
            "objects with id and summary."
        ),
        "extract_entities": (
            "Extract named entities (people, organizations, locations) from "
            "the following text. Return as JSON."
        ),
        "classify": "Classify the following news article into categories.",
        "sentiment": "Analyze the sentiment of the following news.",
        "translate": "Translate the following text to the requested target language.",
        "translate_news_delivery": (
            "Translate the provided news alert title and summary. Preserve names, "
            "numbers, dates, URLs, and facts. Return JSON: {\"title\":\"...\",\"summary\":\"...\"}."
        ),
    }

    def __init__(self, provider: LLMProvider | None = None):
        if provider:
            self._provider = provider
        else:
            self._provider = self._create_provider_from_settings()

    def _create_provider_from_settings(self) -> LLMProvider:
        settings = get_settings()
        provider = settings.llm_provider.lower()

        if provider == "openai":
            return OpenAIProvider(
                api_key=settings.llm_api_key,
                model=settings.llm_model,
                base_url=settings.llm_base_url,
                max_tokens=settings.llm_max_tokens,
                temperature=settings.llm_temperature,
                timeout=settings.llm_timeout_seconds,
                extra_body=settings.llm_extra_body,
            )
        elif provider == "anthropic":
            return AnthropicProvider(
                api_key=settings.llm_api_key,
                model=settings.llm_model,
                max_tokens=settings.llm_max_tokens,
                temperature=settings.llm_temperature,
                timeout=settings.llm_timeout_seconds,
            )
        elif provider == "ollama":
            return OllamaProvider(
                base_url=settings.llm_base_url or "http://localhost:11434",
                model=settings.llm_model,
                timeout=settings.llm_timeout_seconds,
            )
        elif provider == "llamacpp":
            return LlamaCppProvider(
                base_url=settings.llm_base_url or "http://localhost:8080",
                model=settings.llm_model,
                max_tokens=settings.llm_max_tokens,
                temperature=settings.llm_temperature,
                timeout=settings.llm_timeout_seconds,
            )
        elif provider == "openrouter":
            return OpenRouterProvider(
                api_key=settings.llm_api_key,
                model=settings.llm_model,
                max_tokens=settings.llm_max_tokens,
                temperature=settings.llm_temperature,
                timeout=settings.llm_timeout_seconds,
            )
        else:
            raise ValueError(f"Unknown LLM provider: {provider}")

    async def summarize(self, content: str) -> str:
        """Summarize news content."""
        if not self._provider.is_available():
            raise LLMError("LLM provider not available")

        logger.info(f"Calling LLM to summarize {len(content)} characters")
        response = await self._provider.complete(
            prompt=content,
            system_prompt=self.SYSTEM_PROMPTS["summarize"],
        )
        logger.info(f"LLM summarization complete: {len(response.content)} characters")
        return response.content

    async def summarize_batch(self, items: list[dict[str, str]]) -> dict[str, str]:
        """Summarize multiple news items in one provider request."""

        if not items:
            return {}
        if not self._provider.is_available():
            raise LLMError("LLM provider not available")

        payload = {
            "articles": [
                {
                    "id": item["id"],
                    "title": item.get("title", ""),
                    "content": item.get("content", ""),
                }
                for item in items
            ]
        }
        logger.info("Calling LLM to summarize batch of %s articles", len(items))
        response = await self._provider.complete(
            prompt=json.dumps(payload, ensure_ascii=False),
            system_prompt=self.SYSTEM_PROMPTS["summarize_batch"],
        )

        expected_ids = {item["id"] for item in items}
        result = parse_batch_summary_response(response.content, expected_ids)
        if not result:
            raise LLMError(
                "Batch summary response did not contain summaries for known article IDs: "
                f"{response.content[:500]}"
            )

        logger.info("LLM batch summarization complete: %s/%s summaries", len(result), len(items))
        return result

    async def extract_entities(self, content: str) -> dict[str, list[str]]:
        """Extract entities from content."""
        if not self._provider.is_available():
            raise LLMError("LLM provider not available")

        logger.info(f"Calling LLM to extract entities from {len(content)} characters")
        response = await self._provider.complete(
            prompt=content,
            system_prompt=self.SYSTEM_PROMPTS["extract_entities"],
        )

        try:
            entities = json.loads(strip_json_markdown(response.content))
            logger.info(f"LLM entity extraction complete: {len(entities)} keys found")
            return entities
        except json.JSONDecodeError:
            logger.error(f"Failed to parse entities from LLM response: {response.content[:100]}...")
            return {"error": "Failed to parse entities"}

    async def classify(self, content: str) -> list[str]:
        """Classify content into categories."""
        if not self._provider.is_available():
            raise LLMError("LLM provider not available")

        response = await self._provider.complete(
            prompt=content,
            system_prompt=self.SYSTEM_PROMPTS["classify"],
        )
        return [cat.strip() for cat in response.content.split(",")]

    async def translate(self, content: str, target_language: str = "English") -> str:
        """Translate content to the requested target language."""
        if not self._provider.is_available():
            raise LLMError("LLM provider not available")

        response = await self._provider.complete(
            prompt=content,
            system_prompt=(
                f"{self.SYSTEM_PROMPTS['translate']} Target language: "
                f"{target_language}. Preserve names, numbers, URLs, and facts."
            ),
        )
        return response.content

    async def translate_news_delivery(
        self,
        title: str,
        summary: str,
        target_language: str,
    ) -> dict[str, str]:
        """Translate alert/digest delivery text with news-specific constraints."""

        if not self._provider.is_available():
            raise LLMError("LLM provider not available")

        response = await self._provider.complete(
            prompt=(
                f"Target language: {target_language}\n"
                f"Title: {title[:240]}\n"
                f"Summary: {summary[:800]}"
            ),
            system_prompt=self.SYSTEM_PROMPTS["translate_news_delivery"],
        )
        try:
            parsed = parse_delivery_translation_response(response.content)
        except LLMError:
            raise
        except Exception as exc:
            raise LLMError(f"Failed to parse translated delivery output: {response.content}") from exc

        translated_title = parsed["title"]
        translated_summary = parsed["summary"]
        return {
            "title": translated_title,
            "summary": translated_summary,
        }

    def is_available(self) -> bool:
        """Check if LLM service is available."""
        return self._provider.is_available()


def get_llm_service() -> LLMService:
    """Get configured LLM service instance."""
    return LLMService()


__all__ = [
    "LLMService",
    "LLMProvider",
    "LLMResponse",
    "LLMError",
    "OpenAIProvider",
    "AnthropicProvider",
    "OllamaProvider",
    "LlamaCppProvider",
    "OpenRouterProvider",
    "get_llm_service",
]
