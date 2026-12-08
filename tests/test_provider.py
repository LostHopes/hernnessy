"""Provider endpoint URL resolution (FR-5/AC-13).

Covers standard OpenAI-compatible bases, deployment-style bases that put the
model id in the path (``…/openai/deployments/<model_id>/chat/completions``),
pre-resolved endpoints, and query strings.
"""

import asyncio

import httpx
import pytest

from hernnessy.config import ProviderProfile
from hernnessy.provider import chat_completions_url, stream_chat

_SSE = (
    b'data: {"choices":[{"delta":{"content":"ok"},"finish_reason":null}]}\n\n'
    b"data: [DONE]\n\n"
)


@pytest.mark.parametrize(
    ("base", "model", "expected"),
    [
        (
            "https://api.openai.com/v1",
            "gpt-4o",
            "https://api.openai.com/v1/chat/completions",
        ),
        (
            "https://api.openai.com/v1/",
            "gpt-4o",
            "https://api.openai.com/v1/chat/completions",
        ),
        (
            "https://host/openai/deployments",
            "gpt-4o",
            "https://host/openai/deployments/gpt-4o/chat/completions",
        ),
        (
            "https://host/openai/deployments/",
            "gpt-4o",
            "https://host/openai/deployments/gpt-4o/chat/completions",
        ),
        (
            "https://host/openai/deployments/gpt-4o",
            "gpt-4o",
            "https://host/openai/deployments/gpt-4o/chat/completions",
        ),
        (
            "https://host/openai/deployments/gpt-4o/chat/completions",
            "gpt-4o",
            "https://host/openai/deployments/gpt-4o/chat/completions",
        ),
        (
            "https://host/openai/deployments?api-version=2024-02-01",
            "gpt-4o",
            (
                "https://host/openai/deployments/gpt-4o/chat/completions"
                "?api-version=2024-02-01"
            ),
        ),
        (
            "https://host/openai/deployments/chat/completions?api-version=1",
            "gpt-4o",
            "https://host/openai/deployments/chat/completions?api-version=1",
        ),
    ],
)
def test_chat_completions_url(base: str, model: str, expected: str) -> None:
    assert chat_completions_url(base, model) == expected


def test_model_segment_is_url_encoded() -> None:
    url = chat_completions_url("https://host/openai/deployments", "vendor/model 1")
    assert url == "https://host/openai/deployments/vendor%2Fmodel%201/chat/completions"


def test_empty_model_does_not_add_empty_segment() -> None:
    url = chat_completions_url("https://host/openai/deployments", "")
    assert url == "https://host/openai/deployments/chat/completions"


def test_stream_chat_posts_to_deployment_url() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(
            200, content=_SSE, headers={"content-type": "text/event-stream"}
        )

    profile = ProviderProfile(
        name="foundry",
        base_url="https://host/openai/deployments",
        model="my-deployment",
        api_key_env="TEST_KEY",
        timeout=5.0,
    )

    async def run() -> None:
        async for _event in stream_chat(
            profile,
            "sk-test",
            [{"role": "user", "content": "hi"}],
            [],
            transport=httpx.MockTransport(handler),
        ):
            pass

    asyncio.run(run())
    assert seen == ["https://host/openai/deployments/my-deployment/chat/completions"]
