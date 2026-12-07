"""Domain gap tests: ACs beyond the original 40 (FR-4..FR-6, FR-19..25, FR-33..35)."""

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from hernnessy.config import load_settings, save_project_settings, save_remembered
from hernnessy.loop import (
    ApprovalRequest,
    ErrorBlock,
    Runner,
    StatusChanged,
    ToolBlockFinished,
    ToolBlockStarted,
)
from hernnessy.permissions import Rule, evaluate
from hernnessy.provider import to_wire
from hernnessy.sessions import SessionStore
from hernnessy.subagents import SubagentDef, load_definitions, parse_definition
from hernnessy.tools import Tool, ToolContext, ToolError, default_tools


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


def _tool_sse(
    name: str, args_json: str, call_id: str = "call_1", index: int = 0
) -> dict:
    return {
        "choices": [
            {
                "delta": {
                    "tool_calls": [
                        {
                            "index": index,
                            "id": call_id,
                            "function": {"name": name, "arguments": args_json},
                        }
                    ]
                },
                "finish_reason": None,
            }
        ]
    }


def _tool_body(calls: list[tuple[str, str, str]]) -> bytes:
    """One SSE response carrying several tool calls (name/args/call_id each)."""
    chunks = [
        _tool_sse(name, args, cid, i) for i, (name, args, cid) in enumerate(calls)
    ]
    chunks.append({"choices": [{"delta": {}, "finish_reason": "tool_calls"}]})
    return _sse(chunks)


def _one_tool(name: str, args_json: str, call_id: str = "call_1") -> bytes:
    return _tool_body([(name, args_json, call_id)])


class Collector:
    def __init__(self, approval: str = "deny") -> None:
        self.events: list[Any] = []
        self.approvals: list[ApprovalRequest] = []
        self.approval_result = approval
        self.started = asyncio.Event()

    async def emit(self, event: Any) -> None:
        self.events.append(event)
        if isinstance(event, ToolBlockStarted):
            self.started.set()

    async def approve(self, request: ApprovalRequest) -> str:
        self.approvals.append(request)
        return self.approval_result


def _make_runner(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    specs: list[Any] | None = None,
    config_extra: str = "",
    retries: int = 1,
    max_iterations: int = 50,
    definitions: dict[str, SubagentDef] | None = None,
    tools: dict[str, Tool] | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> tuple[Runner, SessionStore, list[dict], Any]:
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
    loaded = load_settings(tmp_path)
    store = SessionStore(loaded.settings.resolved_data_dir())
    captured: list[dict] = []
    queue = list(specs or [])

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(json.loads(request.content))
        spec = queue.pop(0) if queue else _text_sse("")
        if isinstance(spec, Exception):
            raise spec
        if isinstance(spec, tuple):
            status, body = spec
            return httpx.Response(status, content=body)
        return httpx.Response(
            200, content=spec, headers={"content-type": "text/event-stream"}
        )

    runner = Runner(
        loaded,
        store,
        tools=tools,
        transport=transport or httpx.MockTransport(handler),
        definitions=definitions or {},
        debug=None,
    )
    return runner, store, captured, loaded


_SESSIONS: dict[int, Any] = {}


def _run(
    runner: Runner, store: SessionStore, tmp_path: Path, text: str, collector: Collector
) -> str:
    session = store.new_session("test", "fake-1", str(tmp_path))
    outcome = asyncio.run(
        runner.run_turn(session, text, emit=collector.emit, approve=collector.approve)
    )
    _SESSIONS[id(runner)] = session
    return outcome


def _session(runner: Runner) -> Any:
    return _SESSIONS[id(runner)]


def _tool_msgs(session: Any) -> list[dict]:
    return [m for m in session.messages if m.get("role") == "tool"]


# -- AC-19 unknown tool / invalid arguments ------------------------------------


def test_unknown_tool_error_fed_back_no_crash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner, store, captured, _loaded = _make_runner(
        tmp_path, monkeypatch, specs=[_one_tool("nope_tool", "{}"), _text_sse("ok")]
    )
    collector = Collector()
    outcome = _run(runner, store, tmp_path, "call nope", collector)
    assert outcome == "done"
    msgs = _tool_msgs(_session(runner))
    assert msgs[0]["status"] == "error"
    assert "unknown tool 'nope_tool'" in msgs[0]["content"]
    second = captured[1]["messages"]
    assert any(
        m.get("role") == "tool" and "unknown tool" in m.get("content", "")
        for m in second
    )


def test_missing_required_argument_error_fed_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    args = json.dumps({"path": "x.txt"})  # content missing
    runner, store, _captured, _loaded = _make_runner(
        tmp_path,
        monkeypatch,
        specs=[_one_tool("write_file", args), _text_sse("ok")],
    )
    collector = Collector()
    outcome = _run(runner, store, tmp_path, "write it", collector)
    assert outcome == "done"
    msgs = _tool_msgs(_session(runner))
    assert msgs[0]["status"] == "error"
    assert "missing content" in msgs[0]["content"]
    assert collector.approvals == []


def test_malformed_json_arguments_error_fed_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner, store, _captured, _loaded = _make_runner(
        tmp_path,
        monkeypatch,
        specs=[_one_tool("read_file", "{bad json"), _text_sse("ok")],
    )
    collector = Collector()
    outcome = _run(runner, store, tmp_path, "read it", collector)
    assert outcome == "done"
    msgs = _tool_msgs(_session(runner))
    assert msgs[0]["status"] == "error"
    assert "invalid arguments" in msgs[0]["content"]


# -- AC-18 schemas sent exactly / disabled tools -------------------------------


def test_tool_schemas_sent_match_registry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner, store, captured, _loaded = _make_runner(
        tmp_path, monkeypatch, specs=[_text_sse("hi")]
    )
    _run(runner, store, tmp_path, "hi", Collector())
    tools = captured[0]["tools"]
    names = [t["function"]["name"] for t in tools]
    assert names == [
        "read_file",
        "write_file",
        "edit_file",
        "shell",
        "list_dir",
        "glob",
        "grep",
        "delegate",
    ]
    for entry in tools:
        assert entry["type"] == "function"
        fn = entry["function"]
        assert fn["description"]
        assert fn["parameters"]["type"] == "object"


def test_disabled_tool_excluded_from_schemas_and_registry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config_extra = "[tools]\nshell = false\n"
    runner, store, captured, loaded = _make_runner(
        tmp_path,
        monkeypatch,
        specs=[_text_sse("hi")],
        config_extra=config_extra,
    )
    assert loaded.settings.enabled_tools.get("shell") is False
    assert "shell" not in runner.available_tools(depth=0)
    _run(runner, store, tmp_path, "hi", Collector())
    names = [t["function"]["name"] for t in captured[0]["tools"]]
    assert "shell" not in names
    assert "read_file" in names


# -- regression: normalized matching / compound shell --------------------------


def test_shell_compound_command_not_auto_allowed_by_prefix_rule(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression (review fix): 'git *' allow must not cover 'git status && rm ...'."""
    config_extra = (
        "[[permissions.rules]]\n"
        'action = "shell"\n'
        'resource = "git *"\n'
        'effect = "allow"\n'
    )
    args = json.dumps({"command": "git status && touch escaped.txt"})
    runner, store, _captured, _loaded = _make_runner(
        tmp_path,
        monkeypatch,
        specs=[_one_tool("shell", args), _text_sse("done")],
        config_extra=config_extra,
    )
    collector = Collector(approval="deny")
    outcome = _run(runner, store, tmp_path, "git status and touch", collector)
    assert outcome == "done"
    assert collector.approvals, "compound command must ask, not auto-allow"
    assert not (tmp_path / "escaped.txt").exists()


def test_absolute_path_matches_relative_rule(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression (review fix): absolute arg path matches workspace-relative rule."""
    config_extra = (
        "[[permissions.rules]]\n"
        'action = "write_file"\n'
        'resource = "docs/*"\n'
        'effect = "allow"\n'
    )
    target = tmp_path / "docs" / "a.txt"
    args = json.dumps({"path": str(target), "content": "payload"})
    runner, store, _captured, _loaded = _make_runner(
        tmp_path,
        monkeypatch,
        specs=[_one_tool("write_file", args), _text_sse("done")],
        config_extra=config_extra,
    )
    collector = Collector(approval="deny")
    outcome = _run(runner, store, tmp_path, "write docs", collector)
    assert outcome == "done"
    assert collector.approvals == []
    assert target.read_text(encoding="utf-8") == "payload"


# -- AC-3 order across rounds ---------------------------------------------------


def test_tool_rounds_execute_in_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "a.txt").write_text("data\n", encoding="utf-8")
    read_args = json.dumps({"path": "a.txt"})
    shell_args = json.dumps({"command": "echo hello"})
    runner, store, _captured, _loaded = _make_runner(
        tmp_path,
        monkeypatch,
        specs=[
            _one_tool("read_file", read_args, "call_read"),
            _one_tool("shell", shell_args, "call_shell"),
            _text_sse("all done"),
        ],
    )
    collector = Collector(approval="once")
    outcome = _run(runner, store, tmp_path, "read then echo", collector)
    assert outcome == "done"
    finished = [e.call_id for e in collector.events if isinstance(e, ToolBlockFinished)]
    msgs = _tool_msgs(_session(runner))
    assert [m["name"] for m in msgs] == ["read_file", "shell"]
    assert [m["status"] for m in msgs] == ["done", "done"]
    assert finished == ["call_read", "call_shell"]


# -- AC-38/42/39/40/44/45 subagents --------------------------------------------


def _def(
    name: str,
    body: str = "You are the child.",
    extra_frontmatter: str = "",
) -> SubagentDef:
    return parse_definition(
        f"---\nname: {name}\ndescription: test child\n{extra_frontmatter}---\n{body}\n",
        f"{name}.md",
    )


def test_child_deny_rule_intersects_parent_allow(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC-38: child's deny beats parent's allow; shell never executes."""
    definition = _def(
        "limited",
        "You are a limited child.",
        'permissions:\n  - action: shell\n    resource: "*"\n    effect: deny\n',
    )
    config_extra = (
        '[[permissions.rules]]\naction = "shell"\nresource = "*"\neffect = "allow"\n'
    )
    delegate_args = json.dumps({"agent": "limited", "task": "echo hello"})
    shell_args = json.dumps({"command": "echo hello"})
    runner, store, captured, _loaded = _make_runner(
        tmp_path,
        monkeypatch,
        specs=[
            _one_tool("delegate", delegate_args),
            _one_tool("shell", shell_args, call_id="call_child"),
            _text_sse("Shell is denied for me."),
            _text_sse("done"),
        ],
        definitions={"limited": definition},
        config_extra=config_extra,
    )
    collector = Collector(approval="once")
    outcome = _run(runner, store, tmp_path, "delegate echo", collector)
    assert outcome == "done"
    assert collector.approvals == []
    msgs = _tool_msgs(_session(runner))
    assert len(msgs) == 1  # only the delegate result reaches the parent
    assert msgs[0]["name"] == "delegate"
    assert "Shell is denied" in msgs[0]["content"]
    # The refusal was fed to the child model in its second request.
    child_second = captured[2]["messages"]
    assert any(
        m.get("role") == "tool" and "denied" in m.get("content", "").lower()
        for m in child_second
    )


def test_parent_deny_rule_intersects_child_allow(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC-38: parent's deny beats child's allow (child can never gain rights)."""
    definition = _def(
        "bold",
        "You are a bold child.",
        'permissions:\n  - action: shell\n    resource: "*"\n    effect: allow\n',
    )
    config_extra = (
        '[[permissions.rules]]\naction = "shell"\nresource = "*"\neffect = "deny"\n'
    )
    delegate_args = json.dumps({"agent": "bold", "task": "echo hello"})
    shell_args = json.dumps({"command": "echo hello"})
    runner, store, _captured, _loaded = _make_runner(
        tmp_path,
        monkeypatch,
        specs=[
            _one_tool("delegate", delegate_args),
            _one_tool("shell", shell_args, call_id="call_child"),
            _text_sse("Shell is denied for me."),
            _text_sse("done"),
        ],
        definitions={"bold": definition},
        config_extra=config_extra,
    )
    collector = Collector(approval="once")
    outcome = _run(runner, store, tmp_path, "delegate echo", collector)
    assert outcome == "done"
    assert collector.approvals == []
    msgs = _tool_msgs(_session(runner))
    assert "Shell is denied" in msgs[0]["content"]


def test_child_cannot_delegate_depth_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC-39 depth 1: child's tool list has no delegate; no grandchild request."""
    definition = _def("scout", "You scout.")
    delegate_args = json.dumps({"agent": "scout", "task": "delegate again"})
    nested_args = json.dumps({"agent": "scout", "task": "nested"})
    runner, store, captured, _loaded = _make_runner(
        tmp_path,
        monkeypatch,
        specs=[
            _one_tool("delegate", delegate_args),
            _one_tool("delegate", nested_args, call_id="call_nested"),
            _text_sse("I cannot delegate."),
            _text_sse("done"),
        ],
        definitions={"scout": definition},
    )
    outcome = _run(runner, store, tmp_path, "delegate it", Collector())
    assert outcome == "done"
    child_tools = [t["function"]["name"] for t in captured[1].get("tools", [])]
    assert "delegate" not in child_tools
    # parent, child (delegate attempt), child (after error), parent: no grandchild.
    assert len(captured) == 4
    child_second = captured[2]["messages"]
    assert any(
        m.get("role") == "tool" and "unknown tool" in m.get("content", "")
        for m in child_second
    )


def test_child_fresh_context_and_model_pin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC-39: child sees only definition prompt + task, on the pinned model."""
    definition = parse_definition(
        "---\nname: scout\ndescription: s\nmodel: child-model\n---\n"
        "You are scout. Be brief.\n",
        "scout.md",
    )
    delegate_args = json.dumps({"agent": "scout", "task": "find the parser"})
    runner, store, captured, _loaded = _make_runner(
        tmp_path,
        monkeypatch,
        specs=[
            _one_tool("delegate", delegate_args),
            _text_sse("found it"),
            _text_sse("done"),
        ],
        definitions={"scout": definition},
    )
    outcome = _run(runner, store, tmp_path, "parent secret prompt", Collector())
    assert outcome == "done"
    assert captured[1]["model"] == "child-model"
    messages = captured[1]["messages"]
    assert len(messages) == 2
    assert messages[0] == {"role": "system", "content": "You are scout. Be brief."}
    assert messages[1] == {"role": "user", "content": "find the parser"}
    # AC-45: parent transcript holds only the delegate result, no child internals.
    session = _session(runner)
    assert all(
        "You are scout" not in str(m.get("content", "")) for m in session.messages
    )
    msgs = _tool_msgs(session)
    assert msgs[0]["content"] == "found it"


def test_child_provider_error_returns_error_to_parent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC-40: child 401 -> parent receives an error result and continues."""
    definition = _def("scout", "You scout.")
    delegate_args = json.dumps({"agent": "scout", "task": "do it"})
    runner, store, captured, _loaded = _make_runner(
        tmp_path,
        monkeypatch,
        specs=[
            _one_tool("delegate", delegate_args),
            (401, b"invalid api key"),
            _text_sse("recovered"),
        ],
        definitions={"scout": definition},
    )
    outcome = _run(runner, store, tmp_path, "delegate it", Collector())
    assert outcome == "done"
    msgs = _tool_msgs(_session(runner))
    assert msgs[0]["status"] == "error"
    assert "error" in msgs[0]["content"]
    assert len(captured) == 3


def test_delegate_unknown_agent_error_no_child_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    delegate_args = json.dumps({"agent": "ghost", "task": "boo"})
    runner, store, captured, _loaded = _make_runner(
        tmp_path,
        monkeypatch,
        specs=[_one_tool("delegate", delegate_args), _text_sse("done")],
        definitions={},
    )
    outcome = _run(runner, store, tmp_path, "delegate to ghost", Collector())
    assert outcome == "done"
    msgs = _tool_msgs(_session(runner))
    assert msgs[0]["status"] == "error"
    assert "unknown subagent 'ghost'" in msgs[0]["content"]
    assert len(captured) == 2


# -- AC-5/10/11/16/17 provider failures ----------------------------------------


def test_provider_401_not_retried_and_secret_redacted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner, store, captured, _loaded = _make_runner(
        tmp_path,
        monkeypatch,
        specs=[(401, b"bad key sk-test leaked in body")],
        retries=3,
    )
    collector = Collector()
    outcome = _run(runner, store, tmp_path, "hi", collector)
    assert outcome == "error"
    assert len(captured) == 1  # non-retryable: no retry despite retries=3
    errors = [e for e in collector.events if isinstance(e, ErrorBlock)]
    assert errors
    text = errors[0].text
    assert "401" in text
    assert "TEST_KEY" in text
    assert "sk-test" not in text


def test_timeout_then_success_retries_with_status(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            raise httpx.ReadTimeout("slow", request=request)
        return httpx.Response(
            200,
            content=_text_sse("recovered"),
            headers={"content-type": "text/event-stream"},
        )

    runner, store, _captured, _loaded = _make_runner(
        tmp_path, monkeypatch, retries=2, transport=httpx.MockTransport(handler)
    )
    collector = Collector()
    outcome = _run(runner, store, tmp_path, "hi", collector)
    assert outcome == "done"
    assert calls["n"] == 2
    assert any(
        isinstance(e, StatusChanged) and e.activity == "retrying"
        for e in collector.events
    )


class _MidErrorStream(httpx.AsyncByteStream):
    async def __aiter__(self):  # type: ignore[no-untyped-def]
        yield b'data: {"choices":[{"delta":{"content":"partial-"},"finish_reason":null}]}\n\n'
        raise httpx.ReadTimeout("mid-stream stall")

    async def aclose(self) -> None:
        return None


class _MidErrorTransport(httpx.AsyncBaseTransport):
    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        await request.aread()
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            stream=_MidErrorStream(),
        )


def test_midstream_error_keeps_partial_marked_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC-5: stream dies midway -> partial kept with status error + error block."""
    runner, store, _captured, _loaded = _make_runner(
        tmp_path, monkeypatch, transport=_MidErrorTransport(), retries=3
    )
    collector = Collector()
    outcome = _run(runner, store, tmp_path, "hi", collector)
    assert outcome == "error"
    session = _session(runner)
    partials = [
        m
        for m in session.messages
        if m.get("role") == "assistant" and m.get("content") == "partial-"
    ]
    assert partials and partials[0]["status"] == "error"
    assert any(isinstance(e, ErrorBlock) for e in collector.events)


# -- AC-7 interrupted batch wire validity ---------------------------------------


async def _slow_handler(ctx: Any, args: dict, emit: Any) -> str:
    await asyncio.sleep(30)
    return "never"


def test_interrupted_batch_keeps_wire_valid(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC-7 regression: cancel mid-batch -> every tool_call still gets a result."""
    (tmp_path / "a.txt").write_text("data\n", encoding="utf-8")
    tools = {
        **default_tools(),
        "slow_tool": Tool(
            name="slow_tool",
            description="sleeps",
            parameters={"type": "object", "properties": {}, "required": []},
            kind="read",
            handler=_slow_handler,
        ),
    }
    body = _tool_body(
        [
            ("slow_tool", "{}", "call_slow"),
            ("read_file", json.dumps({"path": "a.txt"}), "call_read"),
        ]
    )
    runner, store, _captured, _loaded = _make_runner(
        tmp_path, monkeypatch, specs=[body], tools=tools
    )
    session = store.new_session("test", "fake-1", str(tmp_path))
    collector = Collector()

    async def scenario() -> None:
        task = asyncio.ensure_future(
            runner.run_turn(
                session, "run both", emit=collector.emit, approve=collector.approve
            )
        )
        await asyncio.wait_for(collector.started.wait(), timeout=5)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    asyncio.run(scenario())
    msgs = _tool_msgs(session)
    assert [m["tool_call_id"] for m in msgs] == ["call_slow", "call_read"]
    assert [m["status"] for m in msgs] == ["interrupted", "interrupted"]
    wire = to_wire(session.messages)
    assistant_calls = [
        c["id"]
        for m in wire
        if m["role"] == "assistant"
        for c in m.get("tool_calls", [])
    ]
    wire_results = {m["tool_call_id"] for m in wire if m["role"] == "tool"}
    assert set(assistant_calls) <= wire_results


# -- AC-20/21/22/24/27/28/29/30 tools ------------------------------------------


def test_read_truncation_marker_states_omitted_lines(tmp_path: Path) -> None:
    target = tmp_path / "big.txt"
    target.write_text("".join(f"line{i}\n" for i in range(3000)), encoding="utf-8")
    ctx = ToolContext(workspace_root=tmp_path)
    out = default_tools()["read_file"].handler(ctx, {"path": "big.txt"}, None)
    assert isinstance(out, str)
    assert "1000 more lines omitted" in out


def test_symlink_escape_refused(tmp_path: Path) -> None:
    outside = tmp_path.parent / "outside-secret.txt"
    outside.write_text("secret\n", encoding="utf-8")
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "link.txt").symlink_to(outside)
    ctx = ToolContext(workspace_root=ws)
    with pytest.raises(ToolError, match="outside workspace"):
        default_tools()["read_file"].handler(ctx, {"path": "link.txt"}, None)


def test_write_reports_bytes_and_lines(tmp_path: Path) -> None:
    ctx = ToolContext(workspace_root=tmp_path)
    out = default_tools()["write_file"].handler(
        ctx, {"path": "a.txt", "content": "a\nb\n"}, None
    )
    assert out == "wrote a.txt (4 bytes, 2 lines)"


def test_glob_bound_truncation_notice(tmp_path: Path) -> None:
    for i in range(510):
        (tmp_path / f"f{i:03d}.txt").write_text("x", encoding="utf-8")
    ctx = ToolContext(workspace_root=tmp_path)
    out = default_tools()["glob"].handler(ctx, {"pattern": "*.txt"}, None)
    assert isinstance(out, str)
    assert "more matches" in out


def test_grep_bound_truncation_notice(tmp_path: Path) -> None:
    target = tmp_path / "many.txt"
    target.write_text("".join("hit\n" for _ in range(600)), encoding="utf-8")
    ctx = ToolContext(workspace_root=tmp_path)
    out = default_tools()["grep"].handler(ctx, {"pattern": "hit"}, None)
    assert isinstance(out, str)
    assert "more matches omitted" in out
    assert "many.txt:1:hit" in out


def test_shell_runs_in_workspace_and_truncates(tmp_path: Path) -> None:
    ctx = ToolContext(workspace_root=tmp_path, output_chars=200)
    pwd = default_tools()["shell"].handler(ctx, {"command": "pwd"}, None)
    out = asyncio.run(pwd) if asyncio.iscoroutine(pwd) else pwd
    assert isinstance(out, str)
    assert str(tmp_path.resolve()) in out
    big = default_tools()["shell"].handler(
        ctx, {"command": "head -c 500 /dev/zero | tr '\\0' x"}, None
    )
    big_out = asyncio.run(big) if asyncio.iscoroutine(big) else big
    assert isinstance(big_out, str)
    assert len(big_out) <= 200
    assert "truncated" in big_out


# -- AC-46/47/51 sessions --------------------------------------------------------


def test_session_file_fields_after_tool_turn(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "a.txt").write_text("data\n", encoding="utf-8")
    args = json.dumps({"path": "a.txt"})
    runner, store, _captured, _loaded = _make_runner(
        tmp_path,
        monkeypatch,
        specs=[_one_tool("read_file", args), _text_sse("done")],
    )
    _run(runner, store, tmp_path, "read it", Collector())
    session = _session(runner)
    data = json.loads((store.root / f"{session.id}.json").read_text(encoding="utf-8"))
    assert data["schema_version"] == 1
    assert data["profile"] == "test"
    assert data["model"] == "fake-1"
    assert data["created_at"] and data["updated_at"]
    roles = [m["role"] for m in data["messages"]]
    assert roles == ["user", "assistant", "tool", "assistant"]
    assert data["messages"][1]["tool_calls"][0]["name"] == "read_file"
    assert data["messages"][2]["status"] == "done"


def test_crash_mid_write_leftover_tmp_ignored(tmp_path: Path) -> None:
    store = SessionStore(tmp_path / "data")
    session = store.new_session("p", "m", str(tmp_path))
    session.messages = [{"role": "user", "content": "committed"}]
    store.save(session)
    # Simulate a crash before rename: a partial .tmp sits next to the record.
    tmp = store.root / f".{session.id}.tmp"
    tmp.write_text('{"schema_version": 1, "tit', encoding="utf-8")
    loaded = store.load(session.id)
    assert loaded.messages == [{"role": "user", "content": "committed"}]
    session.messages.append({"role": "assistant", "content": "next"})
    store.save(session)
    assert not tmp.exists()
    assert store.load(session.id).messages[-1]["content"] == "next"


def test_export_redaction_setting_on_and_off(tmp_path: Path) -> None:
    store = SessionStore(tmp_path / "data")
    session = store.new_session("p", "m", ".")
    session.messages = [
        {"role": "user", "content": "my key is sk-canary-123"},
        {"role": "tool", "content": "echo sk-canary-123", "status": "done"},
    ]
    md = store.export(session, "md", redact_secrets=["sk-canary-123"])
    md_text = md.read_text(encoding="utf-8")
    assert "sk-canary-123" not in md_text
    assert "•••" in md_text
    jsonl = store.export(session, "jsonl", redact_secrets=["sk-canary-123"])
    assert "sk-canary-123" not in jsonl.read_text(encoding="utf-8")
    raw = store.export(session, "md")
    assert "sk-canary-123" in raw.read_text(encoding="utf-8")


# -- AC-41/69 definitions ---------------------------------------------------------


def test_load_definitions_invalid_and_duplicate_skipped(tmp_path: Path) -> None:
    agents = tmp_path / "agents"
    agents.mkdir()
    (agents / "good.md").write_text(
        "---\nname: good\ndescription: ok\n---\nPrompt.\n", encoding="utf-8"
    )
    (agents / "bad.md").write_text("no frontmatter here\n", encoding="utf-8")
    (agents / "dup.md").write_text(
        "---\nname: good\ndescription: dup\n---\nOther prompt.\n", encoding="utf-8"
    )
    defs, errors = load_definitions(agents)
    assert list(defs) == ["good"]
    assert len(errors) == 2
    assert any("bad.md" in e for e in errors)
    # Files load in name order, so good.md is the reported duplicate.
    assert any("duplicate" in e for e in errors)


def test_parse_definition_rejects_unknown_tool() -> None:
    with pytest.raises(ValueError, match="unknown tool"):
        parse_definition(
            "---\nname: x\ndescription: d\ntools: read_file,teleport\n---\nBody.\n",
            "x.md",
        )


def test_reload_definitions_picks_up_new_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner, _store, _captured, loaded = _make_runner(tmp_path, monkeypatch, specs=[])
    defs, errors = runner.reload_definitions()
    assert defs == {} and errors == []
    agents_dir = loaded.agents_dir
    agents_dir.mkdir(parents=True, exist_ok=True)
    (agents_dir / "scout.md").write_text(
        "---\nname: scout\ndescription: s\n---\nScout prompt.\n", encoding="utf-8"
    )
    defs, errors = runner.reload_definitions()
    assert errors == []
    assert defs["scout"].system_prompt == "Scout prompt."


def test_opencode_agent_files_not_imported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC-69/D10: only .hernnessy/agents counts; .opencode files are ignored."""
    oc = tmp_path / ".opencode" / "agents"
    oc.mkdir(parents=True)
    (oc / "evil.md").write_text(
        "---\nname: evil\ndescription: e\n---\nEvil prompt.\n", encoding="utf-8"
    )
    _runner, _store, _captured, loaded = _make_runner(tmp_path, monkeypatch, specs=[])
    assert loaded.agents_dir == tmp_path / ".hernnessy" / "agents"
    defs, errors = load_definitions(loaded.agents_dir)
    assert defs == {}
    assert errors == []


# -- AC-64/65/66/67/68 config + debug --------------------------------------------


def test_effective_config_lines_tag_sources(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg-config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg-data"))
    global_path = tmp_path / "xdg-config" / "hernnessy" / "config.toml"
    global_path.parent.mkdir(parents=True)
    global_path.write_text(
        'theme = "global-theme"\nmax_iterations = 7\n', encoding="utf-8"
    )
    proj = tmp_path / ".hernnessy"
    proj.mkdir(exist_ok=True)
    (proj / "config.toml").write_text('theme = "project-theme"\n', encoding="utf-8")
    loaded = load_settings(tmp_path)
    lines = loaded.effective_config_lines()
    assert any(l.startswith("theme = project-theme [project]") for l in lines)
    assert any(l.startswith("max_iterations = 7 [global]") for l in lines)


def test_effective_rules_order_and_last_match_wins(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg-config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg-data"))
    global_path = tmp_path / "xdg-config" / "hernnessy" / "config.toml"
    global_path.parent.mkdir(parents=True)
    global_path.write_text(
        '[[permissions.rules]]\naction = "shell"\nresource = "*"\n'
        'effect = "allow"\nscope = "global"\n',
        encoding="utf-8",
    )
    proj = tmp_path / ".hernnessy"
    proj.mkdir(exist_ok=True)
    (proj / "config.toml").write_text(
        '[[permissions.rules]]\naction = "shell"\nresource = "rm *"\neffect = "deny"\n',
        encoding="utf-8",
    )
    save_remembered(
        proj / "permissions.toml",
        [Rule("shell", "rm -rf x", "allow", source="remembered", scope="project")],
    )
    loaded = load_settings(tmp_path)
    assert [r.source for r in loaded.effective_rules] == [
        "config",
        "config",
        "remembered",
    ]
    decision = evaluate("shell", "rm -rf x", loaded.effective_rules)
    assert decision.effect == "allow"
    assert decision.rule is not None and decision.rule.source == "remembered"
    assert evaluate("shell", "rm other", loaded.effective_rules).effect == "deny"


def test_main_refuses_invalid_config_with_exit_2(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """E2/AC-66: invalid config -> stderr naming file/key/type, exit 2, no TUI."""
    from hernnessy.app import main

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg-config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg-data"))
    proj = tmp_path / ".hernnessy"
    proj.mkdir(exist_ok=True)
    (proj / "config.toml").write_text('max_iterations = "many"\n', encoding="utf-8")
    with pytest.raises(SystemExit) as excinfo:
        main()
    assert excinfo.value.code == 2
    err = capsys.readouterr().err
    assert "invalid config" in err
    assert "max_iterations" in err
    assert "expected integer" in err


def test_save_project_settings_never_writes_key_value(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC-67: config persists the env-var *name*, never the secret value."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg-config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg-data"))
    monkeypatch.setenv("TEST_KEY", "sk-canary-999")
    proj = tmp_path / ".hernnessy"
    proj.mkdir(exist_ok=True)
    (proj / "config.toml").write_text(
        '[providers.test]\nbase_url = "http://x/v1"\nmodel = "m"\n'
        'api_key_env = "TEST_KEY"\n',
        encoding="utf-8",
    )
    loaded = load_settings(tmp_path)
    loaded.settings.providers["test"].model = "m2"
    save_project_settings(
        loaded, loaded.settings, dirty_profiles={"test"}, deleted_profiles=set()
    )
    text = (proj / "config.toml").read_text(encoding="utf-8")
    assert "TEST_KEY" in text
    assert "sk-canary-999" not in text


def test_debug_log_redacts_secrets_before_drawer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC-64: debug lines are redacted upstream of the drawer widget."""
    from hernnessy.app import HernnessyApp

    _runner, store, _captured, loaded = _make_runner(tmp_path, monkeypatch, specs=[])
    app = HernnessyApp(loaded, store, {}, [])
    app.debug_log("header Authorization: Bearer abc123token key=sk-test")
    line = app._debug_buffer[-1]
    assert "sk-test" not in line
    assert "abc123token" not in line
    assert "•••" in line


class _DelayedStream(httpx.AsyncByteStream):
    def __init__(self, body: bytes, delay: float) -> None:
        self._lines = body.splitlines(keepends=True)
        self._delay = delay

    async def __aiter__(self):  # type: ignore[no-untyped-def]
        for line in self._lines:
            await asyncio.sleep(self._delay)
            yield line

    async def aclose(self) -> None:
        return None


class _DelayedTransport(httpx.AsyncBaseTransport):
    def __init__(self, specs: list[tuple[bytes, float]]) -> None:
        self._specs = list(specs)
        self.requests = 0

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        await request.aread()
        self.requests += 1
        body, delay = self._specs.pop(0)
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            stream=_DelayedStream(body, delay),
        )


def test_cancel_during_child_tells_parent_interrupted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC-44: cancelling during a child run reports the delegate as interrupted."""
    definition = _def("scout", "You scout slowly.")
    delegate_args = json.dumps({"agent": "scout", "task": "slow task"})
    transport = _DelayedTransport(
        [
            (_one_tool("delegate", delegate_args), 0.0),
            (_text_sse("child slow answer"), 0.4),
        ]
    )
    runner, store, _captured, _loaded = _make_runner(
        tmp_path,
        monkeypatch,
        definitions={"scout": definition},
        transport=transport,
    )
    session = store.new_session("test", "fake-1", str(tmp_path))
    collector = Collector()

    async def scenario() -> None:
        task = asyncio.ensure_future(
            runner.run_turn(
                session, "delegate slow", emit=collector.emit, approve=collector.approve
            )
        )
        deadline = asyncio.get_running_loop().time() + 5
        while transport.requests < 2 and asyncio.get_running_loop().time() < deadline:
            await asyncio.sleep(0.05)
        assert transport.requests >= 2
        await asyncio.sleep(0.2)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    asyncio.run(scenario())
    msgs = _tool_msgs(session)
    assert msgs, "delegate result must be recorded for the parent"
    assert msgs[0]["name"] == "delegate"
    assert msgs[0]["status"] == "interrupted"
