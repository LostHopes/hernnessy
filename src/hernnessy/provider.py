"""OpenAI-compatible streaming chat client (FR-5..FR-7).

One client interface for any OpenAI-compatible chat endpoint (OpenAI,
OpenRouter, local servers, ...). Streaming uses SSE; tool-call deltas are
yielded incrementally and accumulated by the agent loop.
"""

from __future__ import annotations

import json
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING
from urllib.parse import quote

import httpx

if TYPE_CHECKING:
    from hernnessy.config import ProviderProfile

DebugFn = Callable[[str], None]


@dataclass(frozen=True)
class TextDelta:
    text: str


@dataclass(frozen=True)
class ToolCallDelta:
    index: int
    call_id: str | None = None
    name: str | None = None
    args_fragment: str = ""


@dataclass(frozen=True)
class StreamDone:
    finish_reason: str


StreamEvent = TextDelta | ToolCallDelta | StreamDone


class ProviderError(Exception):
    """Provider failure, classified for the loop's retry policy (AC-10/11)."""

    def __init__(
        self,
        message: str,
        *,
        status: int | None = None,
        retryable: bool = False,
        timed_out: bool = False,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.message = message
        self.retryable = retryable
        self.timed_out = timed_out


def redact(text: str, *secrets: str) -> str:
    """Replace secret values (and bearer tokens) before text reaches a UI."""
    out = text
    for secret in secrets:
        if secret:
            out = out.replace(secret, "•••")
    return out


def chat_completions_url(base_url: str, model: str) -> str:
    """Resolve the chat-completions endpoint from a base URL and model.

    Three base shapes are supported (trailing slashes are ignored; any query
    string is preserved and kept at the end of the resolved URL):

    * standard OpenAI-compatible base (e.g. ``https://api.openai.com/v1``)
      → ``<base>/chat/completions``;
    * deployment-style base ending in ``/deployments`` (Azure/Foundry-style,
      e.g. ``https://host/openai/deployments``) → the model id is inserted as
      the deployment segment:
      ``<base>/<model_id>/chat/completions``;
    * a base that already names the full endpoint (ends with
      ``/chat/completions``) → used as-is and never doubled.
    """
    base = base_url.strip()
    if not base:
        return base
    path, has_query, query = base.partition("?")
    path = path.rstrip("/")
    deployment = quote(model.strip(), safe="")
    if path.endswith("/chat/completions"):
        resolved = path
    elif path.endswith("/deployments") and deployment:
        resolved = f"{path}/{deployment}/chat/completions"
    else:
        resolved = f"{path}/chat/completions"
    return f"{resolved}?{query}" if has_query else resolved


def to_wire(messages: list[dict]) -> list[dict]:
    """Convert stored session messages to the OpenAI wire format."""
    out: list[dict] = []
    for m in messages:
        role = m.get("role", "user")
        if role == "assistant":
            item: dict = {"role": "assistant", "content": m.get("content") or ""}
            calls = m.get("tool_calls") or []
            if calls:
                item["tool_calls"] = [
                    {
                        "id": c.get("id", ""),
                        "type": "function",
                        "function": {
                            "name": c.get("name", ""),
                            "arguments": c.get("arguments", ""),
                        },
                    }
                    for c in calls
                ]
            out.append(item)
        elif role == "tool":
            out.append(
                {
                    "role": "tool",
                    "tool_call_id": m.get("tool_call_id", ""),
                    "content": m.get("content", ""),
                }
            )
        else:
            out.append({"role": role, "content": m.get("content", "")})
    return out


def _classify_status(status: int, body: str, api_key: str) -> ProviderError:
    retryable = status in (408, 409, 425, 429) or status >= 500
    detail = redact(body.strip()[:400], api_key)
    return ProviderError(f"HTTP {status}: {detail}", status=status, retryable=retryable)


def _safe_index(value: object) -> int:
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    if isinstance(value, str):
        try:
            return int(value)
        except ValueError:
            return 0
    return 0


async def stream_chat(
    profile: ProviderProfile,
    api_key: str,
    wire_messages: list[dict],
    tool_schemas: list[dict],
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    debug: DebugFn | None = None,
) -> AsyncIterator[StreamEvent]:
    """Stream one chat completion; yields TextDelta/ToolCallDelta/StreamDone."""
    url = chat_completions_url(profile.base_url, profile.model)
    payload: dict = {
        "model": profile.model,
        "messages": wire_messages,
        "stream": True,
    }
    if tool_schemas:
        payload["tools"] = tool_schemas
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    timeout = httpx.Timeout(profile.timeout, connect=min(10.0, profile.timeout))
    deadline = time.monotonic() + max(profile.timeout * 20, 300.0)
    if debug is not None:
        debug(f"→ POST {url} model={profile.model} messages={len(wire_messages)}")
        body_text = json.dumps(payload, ensure_ascii=False)
        if len(body_text) > 4000:
            body_text = body_text[:4000] + "…"
        debug(f"request body: {redact(body_text, api_key)}")
    try:
        async with (
            httpx.AsyncClient(timeout=timeout, transport=transport) as client,
            client.stream("POST", url, json=payload, headers=headers) as resp,
        ):
            if resp.status_code >= 400:
                body = (await resp.aread()).decode("utf-8", "replace")
                if debug is not None:
                    debug(f"← {resp.status_code} {redact(body[:200], api_key)}")
                raise _classify_status(resp.status_code, body, api_key)
            if debug is not None:
                debug(f"← {resp.status_code} {profile.model}")
            async for line in resp.aiter_lines():
                if time.monotonic() > deadline:
                    raise ProviderError(
                        "stream exceeded overall deadline "
                        f"({max(profile.timeout * 20, 300.0):g}s)",
                        retryable=True,
                        timed_out=True,
                    )
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    obj = json.loads(data)
                except json.JSONDecodeError:
                    continue
                for choice in obj.get("choices") or []:
                    delta = choice.get("delta") or {}
                    content = delta.get("content")
                    if content:
                        yield TextDelta(content)
                    for tc in delta.get("tool_calls") or []:
                        fn = tc.get("function") or {}
                        yield ToolCallDelta(
                            index=_safe_index(tc.get("index")),
                            call_id=tc.get("id"),
                            name=fn.get("name"),
                            args_fragment=fn.get("arguments") or "",
                        )
                    finish = choice.get("finish_reason")
                    if finish:
                        yield StreamDone(str(finish))
    except httpx.TimeoutException as e:
        raise ProviderError(
            f"request timed out after {profile.timeout:g}s",
            retryable=True,
            timed_out=True,
        ) from e
    except httpx.HTTPError as e:
        raise ProviderError(
            redact(f"connection error: {e}", api_key), retryable=True
        ) from e
