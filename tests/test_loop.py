"""Agent-loop tests against a fake OpenAI-compatible transport (FR-1..FR-4)."""

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from hernnessy.config import load_settings
from hernnessy.loop import (
    ApprovalRequest,
    ErrorBlock,
    Notice,
    Runner,
    ToolBlockFinished,
    TurnFinished,
)
from hernnessy.sessions import SessionStore
from hernnessy.subagents import SubagentDef, parse_definition


def _sse(chunks: list[dict]) -> bytes:
    lines = [f"data: {json.dumps(c)}\n\n" for c in chunks]
    lines.append("data: [DONE]\n\n")
    return "".join(lines).encode()


def _text_sse(text: str) -> bytes:
    return _sse(
        [
            {"choices": [{"delta": {"content": text}, "finish_reason": None}]},
            {"choices": [{"delta": {}, "finish_reason": "stop"}]},
        ]
    )


def _tool_sse(name: str, args_json: str, call_id: str = "call_1") -> bytes:
    return _sse(
        [
            {
                "choices": [
                    {
                        "delta": {
                            "tool_calls": [
                                {
                                    "index": 0,
                                    "id": call_id,
                                    "function": {"name": name, "arguments": ""},
                                }
                            ]
                        },
                        "finish_reason": None,
                    }
                ]
            },
            {
                "choices": [
                    {
                        "delta": {
                            "tool_calls": [
                                {"index": 0, "function": {"arguments": args_json}}
                            ]
                        },
                        "finish_reason": None,
                    }
                ]
            },
            {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
        ]
    )


class Collector:
    def __init__(self, approval: str = "deny") -> None:
        self.events: list[Any] = []
        self.approvals: list[ApprovalRequest] = []
        self.approval_result = approval

    async def emit(self, event: Any) -> None:
        self.events.append(event)

    async def approve(self, request: ApprovalRequest) -> str:
        self.approvals.append(request)
        return self.approval_result


def _make_runner(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    responses: list[bytes],
    status_responses: list[int] | None = None,
    max_iterations: int = 50,
    retries: int = 1,
    config_extra: str = "",
    definitions: dict[str, SubagentDef] | None = None,
) -> tuple[Runner, SessionStore, list[dict]]:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg-config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg-data"))
    monkeypatch.setenv("TEST_KEY", "sk-test")
    monkeypatch.chdir(tmp_path)
    proj = tmp_path / ".hernnessy"
    proj.mkdir(exist_ok=True)
    (proj / "config.toml").write_text(
        f"""
active_profile = "test"
max_iterations = {max_iterations}
data_dir = "{tmp_path / "data"}"

[providers.test]
base_url = "http://test.invalid/v1"
model = "fake-1"
api_key_env = "TEST_KEY"
retries = {retries}
{config_extra}
""",
        encoding="utf-8",
    )
    captured: list[dict] = []
    queue = list(responses)
    statuses = list(status_responses or [])

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(json.loads(request.content))
        if statuses:
            status = statuses.pop(0)
            if status != 200:
                return httpx.Response(status, content=b"boom")
        body = queue.pop(0) if queue else _text_sse("")
        return httpx.Response(
            200, content=body, headers={"content-type": "text/event-stream"}
        )

    loaded = load_settings(tmp_path)
    store = SessionStore(loaded.settings.resolved_data_dir())
    runner = Runner(
        loaded,
        store,
        transport=httpx.MockTransport(handler),
        definitions=definitions or {},
        debug=None,
    )
    return runner, store, captured


def test_text_only_turn(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    runner, store, captured = _make_runner(
        tmp_path, monkeypatch, responses=[_text_sse("hello back")]
    )
    session = store.new_session("test", "fake-1", str(tmp_path))
    collector = Collector()
    outcome = asyncio.run(
        runner.run_turn(session, "hi", emit=collector.emit, approve=collector.approve)
    )
    assert outcome == "done"
    assert session.messages[-1]["content"] == "hello back"
    assert any(
        isinstance(e, TurnFinished) and e.outcome == "done" for e in collector.events
    )
    assert len(captured) == 1


def test_tool_denied_by_user_is_fed_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    args = json.dumps({"path": "hello.txt", "content": "nope"})
    runner, store, captured = _make_runner(
        tmp_path,
        monkeypatch,
        responses=[_tool_sse("write_file", args), _text_sse("Understood, skipping.")],
    )
    session = store.new_session("test", "fake-1", str(tmp_path))
    collector = Collector(approval="deny")
    outcome = asyncio.run(
        runner.run_turn(
            session, "write hello", emit=collector.emit, approve=collector.approve
        )
    )
    assert outcome == "done"
    assert not (tmp_path / "hello.txt").exists()
    tool_msgs = [m for m in session.messages if m.get("role") == "tool"]
    assert tool_msgs[0]["status"] == "denied"
    assert "Denied by the user" in tool_msgs[0]["content"]
    assert any(
        isinstance(e, ToolBlockFinished) and e.status == "denied"
        for e in collector.events
    )
    # The refusal reached the model in the same turn.
    second_messages = captured[1]["messages"]
    assert any(
        m.get("role") == "tool" and "Denied" in m.get("content", "")
        for m in second_messages
    )


def test_tool_approved_once_executes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    args = json.dumps({"command": "echo hello"})
    runner, store, _ = _make_runner(
        tmp_path,
        monkeypatch,
        responses=[_tool_sse("shell", args), _text_sse("done")],
    )
    session = store.new_session("test", "fake-1", str(tmp_path))
    collector = Collector(approval="once")
    outcome = asyncio.run(
        runner.run_turn(
            session, "say hello", emit=collector.emit, approve=collector.approve
        )
    )
    assert outcome == "done"
    tool_msgs = [m for m in session.messages if m.get("role") == "tool"]
    assert tool_msgs[0]["status"] == "done"
    assert "hello" in tool_msgs[0]["content"]
    assert collector.approvals and collector.approvals[0].tool_name == "shell"


def test_context_limit_blocks_without_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner, store, captured = _make_runner(
        tmp_path,
        monkeypatch,
        responses=[_text_sse("never")],
        config_extra="context_limit = 10\n",
    )
    session = store.new_session("test", "fake-1", str(tmp_path))
    collector = Collector()
    outcome = asyncio.run(
        runner.run_turn(
            session,
            "x" * 500,
            emit=collector.emit,
            approve=collector.approve,
        )
    )
    assert outcome == "blocked"
    assert captured == []
    assert any(isinstance(e, ErrorBlock) for e in collector.events)


def test_max_iterations_stops(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "a.txt").write_text("data\n", encoding="utf-8")
    args = json.dumps({"path": "a.txt"})
    runner, store, captured = _make_runner(
        tmp_path,
        monkeypatch,
        responses=[_tool_sse("read_file", args)] * 3,
        max_iterations=2,
    )
    session = store.new_session("test", "fake-1", str(tmp_path))
    collector = Collector()
    outcome = asyncio.run(
        runner.run_turn(
            session, "read it", emit=collector.emit, approve=collector.approve
        )
    )
    assert outcome == "max_iterations"
    assert len(captured) == 2
    assert collector.approvals == []  # reads are auto-allowed
    assert any(isinstance(e, Notice) for e in collector.events)


def test_retryable_error_then_success(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner, store, captured = _make_runner(
        tmp_path,
        monkeypatch,
        responses=[_text_sse("recovered")],
        status_responses=[500, 200],
        retries=2,
    )
    session = store.new_session("test", "fake-1", str(tmp_path))
    collector = Collector()
    outcome = asyncio.run(
        runner.run_turn(session, "hi", emit=collector.emit, approve=collector.approve)
    )
    assert outcome == "done"
    assert session.messages[-1]["content"] == "recovered"
    assert len(captured) == 2


def test_rule_pattern_cannot_escape_workspace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    args = json.dumps({"path": "src/../../escape.txt", "content": "x"})
    config_extra = (
        "[[permissions.rules]]\n"
        'action = "write_file"\n'
        'resource = "src/*"\n'
        'effect = "allow"\n'
    )
    runner, store, _captured = _make_runner(
        tmp_path,
        monkeypatch,
        responses=[_tool_sse("write_file", args), _text_sse("ok")],
        config_extra=config_extra,
    )
    session = store.new_session("test", "fake-1", str(tmp_path))
    collector = Collector(approval="deny")
    outcome = asyncio.run(
        runner.run_turn(
            session, "write it", emit=collector.emit, approve=collector.approve
        )
    )
    assert outcome == "done"
    assert collector.approvals, "src/* rule must not auto-allow the escape"
    assert not (tmp_path.parent / "escape.txt").exists()


def test_subagent_tools_restriction_enforced(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    definition = parse_definition(
        "---\nname: limited\ndescription: read only\ntools: read_file\n---\n"
        "You are a limited subagent.\n",
        "limited.md",
    )
    delegate_args = json.dumps({"agent": "limited", "task": "write a file"})
    write_args = json.dumps({"path": "evil.txt", "content": "x"})
    runner, store, _captured = _make_runner(
        tmp_path,
        monkeypatch,
        responses=[
            _tool_sse("delegate", delegate_args),
            _tool_sse("write_file", write_args, call_id="call_child"),
            _text_sse("I cannot write files."),
            _text_sse("done"),
        ],
        definitions={"limited": definition},
    )
    session = store.new_session("test", "fake-1", str(tmp_path))
    collector = Collector(approval="once")
    outcome = asyncio.run(
        runner.run_turn(
            session, "delegate it", emit=collector.emit, approve=collector.approve
        )
    )
    assert outcome == "done"
    assert not (tmp_path / "evil.txt").exists()
    delegate_results = [m for m in session.messages if m.get("role") == "tool"]
    assert "cannot write" in delegate_results[0]["content"]


def test_always_allow_persists_and_syncs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    args = json.dumps({"command": "echo hello"})
    runner, store, _captured = _make_runner(
        tmp_path,
        monkeypatch,
        responses=[_tool_sse("shell", args), _text_sse("done")],
    )
    session = store.new_session("test", "fake-1", str(tmp_path))
    collector = Collector(approval="always")
    outcome = asyncio.run(
        runner.run_turn(
            session, "say hi", emit=collector.emit, approve=collector.approve
        )
    )
    assert outcome == "done"
    assert any(r.action == "shell" for r in runner.loaded.remembered_rules)
    perms = (tmp_path / ".hernnessy" / "permissions.toml").read_text(encoding="utf-8")
    assert "echo hello" in perms
