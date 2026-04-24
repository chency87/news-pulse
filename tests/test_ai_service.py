"""Tests for AI/LLM service."""


import httpx
import pytest

from news_pulse.ai.service import (
    LLMError,
    LLMResponse,
    LLMService,
    LlamaCppProvider,
    OpenAIProvider,
)


class MockProvider:
    """Mock LLM provider for testing."""

    def __init__(self, should_fail: bool = False):
        self.should_fail = should_fail

    async def complete(self, prompt: str, system_prompt: str | None = None) -> LLMResponse:
        if self.should_fail:
            raise LLMError("Mock failure")
        return LLMResponse(
            content="Summarized content",
            model="mock",
            usage={"prompt_tokens": 10, "completion_tokens": 5},
        )

    def is_available(self) -> bool:
        return not self.should_fail


def test_llm_response_creation() -> None:
    response = LLMResponse(
        content="Test content",
        model="gpt-4",
        usage={"prompt_tokens": 100},
    )
    assert response.content == "Test content"
    assert response.model == "gpt-4"


def test_summarize_with_mock_provider() -> None:
    service = LLMService(provider=MockProvider())

    import asyncio
    result = asyncio.run(service.summarize("Test news content"))

    assert result == "Summarized content"


def test_summarize_batch_uses_structured_json_contract() -> None:
    class MockBatchProvider(MockProvider):
        def __init__(self) -> None:
            super().__init__()
            self.prompts: list[tuple[str, str | None]] = []

        async def complete(self, prompt: str, system_prompt: str | None = None) -> LLMResponse:
            self.prompts.append((prompt, system_prompt))
            return LLMResponse(
                content=(
                    '{"summaries": ['
                    '{"id": "article-1", "summary": "First summary."},'
                    '{"id": "article-2", "summary": "Second summary."}'
                    ']}'
                ),
                model="mock",
            )

    provider = MockBatchProvider()
    service = LLMService(provider=provider)

    import asyncio

    result = asyncio.run(
        service.summarize_batch(
            [
                {"id": "article-1", "title": "First", "content": "First content"},
                {"id": "article-2", "title": "Second", "content": "Second content"},
            ]
        )
    )

    assert result == {
        "article-1": "First summary.",
        "article-2": "Second summary.",
    }
    assert "summaries" in (provider.prompts[0][1] or "")
    assert '"id": "article-1"' in provider.prompts[0][0]


def test_summarize_batch_accepts_keyed_summary_object() -> None:
    class MockKeyedProvider(MockProvider):
        async def complete(self, prompt: str, system_prompt: str | None = None) -> LLMResponse:
            return LLMResponse(
                content='{"article-1": "First summary.", "article-2": {"summary": "Second summary."}}',
                model="mock",
            )

    service = LLMService(provider=MockKeyedProvider())

    import asyncio

    result = asyncio.run(
        service.summarize_batch(
            [
                {"id": "article-1", "title": "First", "content": "First content"},
                {"id": "article-2", "title": "Second", "content": "Second content"},
            ]
        )
    )

    assert result == {
        "article-1": "First summary.",
        "article-2": "Second summary.",
    }


def test_summarize_batch_accepts_line_based_ids() -> None:
    class MockLineProvider(MockProvider):
        async def complete(self, prompt: str, system_prompt: str | None = None) -> LLMResponse:
            return LLMResponse(
                content=(
                    "article-1: First line summary.\n"
                    "article-2 - Second line summary."
                ),
                model="mock",
            )

    service = LLMService(provider=MockLineProvider())

    import asyncio

    result = asyncio.run(
        service.summarize_batch(
            [
                {"id": "article-1", "title": "First", "content": "First content"},
                {"id": "article-2", "title": "Second", "content": "Second content"},
            ]
        )
    )

    assert result == {
        "article-1": "First line summary.",
        "article-2": "Second line summary.",
    }


def test_summarize_batch_rejects_ambiguous_plain_text() -> None:
    class MockPlainProvider(MockProvider):
        async def complete(self, prompt: str, system_prompt: str | None = None) -> LLMResponse:
            return LLMResponse(content="First summary. Second summary.", model="mock")

    service = LLMService(provider=MockPlainProvider())

    with pytest.raises(LLMError, match="known article IDs"):
        import asyncio

        asyncio.run(
            service.summarize_batch(
                [
                    {"id": "article-1", "title": "First", "content": "First content"},
                    {"id": "article-2", "title": "Second", "content": "Second content"},
                ]
            )
        )


def test_summarize_fallback_when_unavailable() -> None:
    service = LLMService(provider=MockProvider(should_fail=True))

    with pytest.raises(LLMError):
        import asyncio

        asyncio.run(service.summarize("Test content"))


def test_extract_entities() -> None:
    class MockEntityProvider(MockProvider):
        async def complete(self, prompt: str, system_prompt: str | None = None) -> LLMResponse:
            return LLMResponse(
                content='{"people": ["John Doe"], "orgs": ["Acme Corp"]}',
                model="mock",
            )

    service = LLMService(provider=MockEntityProvider())

    import asyncio
    result = asyncio.run(service.extract_entities("John Doe works at Acme Corp"))

    assert "people" in result
    assert result["people"] == ["John Doe"]


def test_classify() -> None:
    class MockClassifyProvider(MockProvider):
        async def complete(self, prompt: str, system_prompt: str | None = None) -> LLMResponse:
            return LLMResponse(content="politics, security, middle-east", model="mock")

    service = LLMService(provider=MockClassifyProvider())

    import asyncio
    result = asyncio.run(service.classify("News about conflict in Middle East"))

    assert "politics" in result
    assert "security" in result


def test_translate_news_delivery_uses_structured_news_prompt() -> None:
    class MockTranslateProvider(MockProvider):
        def __init__(self) -> None:
            super().__init__()
            self.prompts: list[tuple[str, str | None]] = []

        async def complete(self, prompt: str, system_prompt: str | None = None) -> LLMResponse:
            self.prompts.append((prompt, system_prompt))
            return LLMResponse(
                content='{"title": "安全警报", "summary": "重要安全更新。"}',
                model="mock",
            )

    provider = MockTranslateProvider()
    service = LLMService(provider=provider)

    import asyncio

    result = asyncio.run(
        service.translate_news_delivery(
            title="Security alert",
            summary="Important security update.",
            target_language="zh-CN",
        )
    )

    assert result == {"title": "安全警报", "summary": "重要安全更新。"}
    assert "Translate the provided news alert" in (provider.prompts[0][1] or "")
    assert "Target language: zh-CN" in provider.prompts[0][0]


def test_translate_news_delivery_accepts_line_based_output() -> None:
    class MockTranslateProvider(MockProvider):
        async def complete(self, prompt: str, system_prompt: str | None = None) -> LLMResponse:
            return LLMResponse(
                content="Title: 安全警报\nSummary: 重要安全更新。",
                model="mock",
            )

    service = LLMService(provider=MockTranslateProvider())

    import asyncio

    result = asyncio.run(
        service.translate_news_delivery(
            title="Security alert",
            summary="Important security update.",
            target_language="zh-CN",
        )
    )

    assert result == {"title": "安全警报", "summary": "重要安全更新。"}


def test_translate_news_delivery_rejects_empty_output() -> None:
    class MockEmptyProvider(MockProvider):
        async def complete(self, prompt: str, system_prompt: str | None = None) -> LLMResponse:
            return LLMResponse(content="", model="mock")

    service = LLMService(provider=MockEmptyProvider())

    with pytest.raises(LLMError, match="empty delivery translation"):
        import asyncio

        asyncio.run(
            service.translate_news_delivery(
                title="Security alert",
                summary="Important security update.",
                target_language="zh-CN",
            )
        )


def test_is_available() -> None:
    service = LLMService(provider=MockProvider())
    assert service.is_available() is True

    service = LLMService(provider=MockProvider(should_fail=True))
    assert service.is_available() is False


def test_llamacpp_availability_does_not_require_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeResponse:
        status_code = 200

    class FakeClient:
        def __init__(self, timeout: float) -> None:
            self.timeout = timeout

        def __enter__(self) -> "FakeClient":
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def get(self, url: str) -> FakeResponse:
            assert url == "http://llm.test/health"
            return FakeResponse()

    monkeypatch.setattr(httpx, "Client", FakeClient)

    provider = LlamaCppProvider(base_url="llm.test", model="")

    assert provider.is_available() is True


def test_llamacpp_complete_sends_configured_model() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            json={
                "model": "gemma",
                "choices": [{"text": "summary"}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            },
        )

    provider = LlamaCppProvider(
        base_url="llm.test",
        model="gemma",
        timeout=5.0,
        transport=httpx.MockTransport(handler),
    )

    import asyncio

    response = asyncio.run(provider.complete("Summarize this", "You summarize."))

    assert response.content == "summary"
    body = json_from_request(requests[0])
    assert str(requests[0].url) == "http://llm.test/v1/completions"
    assert body["model"] == "gemma"
    assert body["prompt"] == "You summarize.\n\nSummarize this"


def test_llamacpp_complete_wraps_http_error_body() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, text='{"error":"model is required"}')

    provider = LlamaCppProvider(
        base_url="llm.test",
        model="gemma",
        transport=httpx.MockTransport(handler),
    )

    import asyncio

    with pytest.raises(LLMError, match="model is required"):
        asyncio.run(provider.complete("Summarize this"))


def test_system_prompts() -> None:
    assert "summarize" in LLMService.SYSTEM_PROMPTS
    assert "extract_entities" in LLMService.SYSTEM_PROMPTS
    assert "classify" in LLMService.SYSTEM_PROMPTS
    assert len(LLMService.SYSTEM_PROMPTS["summarize"]) > 0


def test_openai_compatible_provider_merges_extra_body() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            json={
                "model": "test-model",
                "choices": [{"message": {"content": "parsed"}}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            },
        )

    provider = OpenAIProvider(
        api_key="uagk_test",
        model="test-model",
        base_url="localhost:8081",
        extra_body={"provider": "gemini", "top_p": 0.8},
        transport=httpx.MockTransport(handler),
    )

    import asyncio

    response = asyncio.run(provider.complete("Parse this news", "You parse news."))

    assert response.content == "parsed"
    assert str(requests[0].url) == "http://localhost:8081/chat/completions"
    assert requests[0].headers["authorization"] == "Bearer uagk_test"
    body = json_from_request(requests[0])
    assert body["provider"] == "gemini"
    assert body["model"] == "test-model"
    assert body["top_p"] == 0.8
    assert body["messages"] == [
        {"role": "system", "content": "You parse news."},
        {"role": "user", "content": "Parse this news"},
    ]


def json_from_request(request: httpx.Request) -> dict[str, object]:
    import json

    return json.loads(request.content.decode("utf-8"))
