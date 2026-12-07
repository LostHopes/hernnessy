"""Pilot UI tests at 80x24 against a fake async transport (FR-26..32, P-*)."""

import asyncio
import json
from pathlib import Path
from typing import Any, cast

import httpx
import pytest
from textual.widgets import DataTable, Static

from hernnessy.app import ChatInput, HernnessyApp
from hernnessy.config import load_settings
from hernnessy.loop import Runner
from hernnessy.sessions import SessionStore
from hernnessy.subagents import SubagentDef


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


def _text_chunks(parts: list[str]) -> bytes:
    chunks: list[dict] = [
        {"choices": [{"delta": {"content": p}, "finish_reason": None}]} for p in parts
    ]
    chunks.append({"choices": [{"delta": {}, "finish_reason": "stop"}]})
    return _sse(chunks)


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


def _tool_fragments_sse(
    name: str, fragments: list[str], call_id: str = "call_1"
) -> bytes:
    chunks: list[dict] = [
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
        }
    ]
    for frag in fragments:
        chunks.append(
            {
                "choices": [
                    {
                        "delta": {
                            "tool_calls": [
                                {"index": 0, "function": {"arguments": frag}}
                            ]
                        },
                        "finish_reason": None,
                    }
                ]
            }
        )
    chunks.append({"choices": [{"delta": {}, "finish_reason": "tool_calls"}]})
    return _sse(chunks)


def _split_lines(body: bytes) -> list[bytes]:
    lines = body.splitlines(keepends=True)
    return lines or [body]


class _ByteStream(httpx.AsyncByteStream):
    def __init__(self, chunks: list[bytes], delay: float = 0.0) -> None:
        self._chunks = chunks
        self._delay = delay

    async def __aiter__(self):  # type: ignore[no-untyped-def]
        for chunk in self._chunks:
            if self._delay:
                await asyncio.sleep(self._delay)
            yield chunk

    async def aclose(self) -> None:
        return None


class FakeTransport(httpx.AsyncBaseTransport):
    """Async transport serving queued SSE specs; records request payloads."""

    def __init__(self, specs: list[Any]) -> None:
        self.specs = list(specs)
        self.captured: list[dict] = []

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        body = await request.aread()
        try:
            self.captured.append(json.loads(body))
        except ValueError, TypeError:
            self.captured.append({})
        spec = self.specs.pop(0) if self.specs else _text_sse("")
        if isinstance(spec, Exception):
            raise spec
        if isinstance(spec, tuple):
            chunks, delay, status, errbody = spec
            if status != 200:
                return httpx.Response(status, content=errbody)
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                stream=_ByteStream(chunks, delay),
            )
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=spec,
        )


def _slow(body: bytes, delay: float) -> tuple[list[bytes], float, int, bytes]:
    return (_split_lines(body), delay, 200, b"")


def _make_app(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    specs: list[Any],
    *,
    config_extra: str = "",
    api_key: str | None = "sk-test",
    definitions: dict[str, SubagentDef] | None = None,
    seed_session: bool = True,
) -> tuple[HernnessyApp, FakeTransport]:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg-config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg-data"))
    if api_key is None:
        monkeypatch.delenv("TEST_KEY", raising=False)
    else:
        monkeypatch.setenv("TEST_KEY", api_key)
    proj = tmp_path / ".hernnessy"
    proj.mkdir(exist_ok=True)
    (proj / "config.toml").write_text(
        f"""
active_profile = "test"
data_dir = "{tmp_path / "data"}"

[providers.test]
base_url = "http://test.invalid/v1"
model = "fake-1"
api_key_env = "TEST_KEY"
retries = 3
{config_extra}
[providers.other]
base_url = "http://test.invalid/v1"
model = "other-1"
api_key_env = "TEST_KEY"
retries = 1
""",
        encoding="utf-8",
    )
    loaded = load_settings(tmp_path)
    store = SessionStore(loaded.settings.resolved_data_dir())
    if seed_session:
        store.save(store.new_session("test", "fake-1", str(tmp_path)))
    app = HernnessyApp(loaded, store, definitions or {}, [])
    transport = FakeTransport(specs)
    app.runner = Runner(
        loaded,
        store,
        transport=transport,
        definitions=definitions or {},
        debug=app.debug_log,
    )
    return app, transport


def _plain(content: Any) -> str:
    plain = getattr(content, "plain", None)
    if isinstance(plain, str):
        return plain
    return str(content)


def _status(app: HernnessyApp) -> str:
    return _plain(app.chat.query_one("#status-bar", Static).content)


def _transcript_text(app: HernnessyApp) -> str:
    parts: list[str] = []
    for widget in app.chat.query("#transcript Static"):
        parts.append(_plain(cast(Any, widget).content))
    for widget in app.chat.query("#transcript Collapsible"):
        parts.append(str(cast(Any, widget).title))
    return "\n".join(parts)


def _focused_id(app: HernnessyApp) -> str | None:
    focused = app.focused
    return str(focused.id) if focused is not None else None


async def _wait_until(pilot: Any, predicate: Any, timeout: float = 8.0) -> None:
    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline:
        if predicate():
            return
        await pilot.pause()
        await asyncio.sleep(0.05)
    raise AssertionError("condition not met within timeout")


async def _type(pilot: Any, text: str) -> None:
    for ch in text:
        await pilot.press("space" if ch == " " else ch)


async def _send(pilot: Any, app: HernnessyApp, text: str) -> None:
    inp = app.chat.query_one("#input", ChatInput)
    inp.focus()
    await pilot.pause()
    await _type(pilot, text)
    await pilot.press("enter")
    await pilot.pause()


def test_pilot_fresh_launch_without_sessions_creates_empty_chat(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P-CHAT-01/OQ1: no saved sessions -> usable empty chat with an active session."""
    app, _transport = _make_app(
        tmp_path, monkeypatch, [_text_sse("hi")], seed_session=False
    )

    async def scenario() -> None:
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            assert app.session is not None
            assert "New session" in _transcript_text(app)

    asyncio.run(scenario())


def test_pilot_launch_idle_empty_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P-CHAT-01: title/transcript/input/status visible, empty notice, focus input."""
    app, _transport = _make_app(tmp_path, monkeypatch, [_text_sse("hi")])

    async def scenario() -> None:
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            assert app.session is not None
            for wid in ("#title-bar", "#transcript", "#input", "#status-bar"):
                widget = app.chat.query_one(wid)
                assert widget.styles.display != "none", wid
            text = _transcript_text(app)
            assert "New session" in text
            assert "Type below" in text
            assert "fake-1" in _status(app)
            assert "idle" in _status(app)
            assert _focused_id(app) == "input"

    asyncio.run(scenario())


def test_pilot_send_text_reply_and_back_to_idle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P-CHAT-02/AC-1: prompt sends, assistant appears, status idle, input refocused."""
    app, transport = _make_app(tmp_path, monkeypatch, [_text_sse("hello back")])

    async def scenario() -> None:
        async with app.run_test(size=(80, 24)) as pilot:
            await _send(pilot, app, "hi there")

            def done() -> bool:
                return (
                    "idle" in _status(app)
                    and app.session is not None
                    and any(
                        m.get("content") == "hello back" for m in app.session.messages
                    )
                )

            await _wait_until(pilot, done)
            assert "you> hi there" in _transcript_text(app)
            assert "hello back" in _transcript_text(app)
            inp = app.chat.query_one("#input", ChatInput)
            assert inp.text == ""
            assert _focused_id(app) == "input"
            assert len(transport.captured) == 1

    asyncio.run(scenario())


def test_pilot_too_small_at_79_and_23(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P-CHAT-15/E1: below 80x24 only too-small message; restoring size returns chat."""
    app, _transport = _make_app(tmp_path, monkeypatch, [_text_sse("hi")])

    async def scenario() -> None:
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            await pilot.resize_terminal(79, 24)
            await pilot.pause()
            too_small = _plain(app.chat.query_one("#too-small", Static).content)
            assert "Terminal too small" in too_small
            assert "79×24" in too_small
            transcript = app.chat.query_one("#transcript")
            assert transcript.styles.display == "none"
            await pilot.resize_terminal(80, 23)
            await pilot.pause()
            too_small = _plain(app.chat.query_one("#too-small", Static).content)
            assert "80×23" in too_small
            await pilot.resize_terminal(80, 24)
            await pilot.pause()
            assert app.chat.query_one("#input", ChatInput).styles.display != "none"

    asyncio.run(scenario())


def test_pilot_missing_api_key_banner_blocks_sending(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """E3/AC-14: missing-key banner names the env var and sending sends nothing."""
    app, transport = _make_app(
        tmp_path, monkeypatch, [_text_sse("never")], api_key=None
    )

    async def scenario() -> None:
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            banner = _plain(app.chat.query_one("#chat-banner", Static).content)
            assert "Missing API key" in banner
            assert "TEST_KEY" in banner
            await _send(pilot, app, "hello")
            await pilot.pause()
            assert transport.captured == []
            assert "sending disabled" in _status(app)

    asyncio.run(scenario())


def test_pilot_ctrl_enter_inserts_newline_then_send(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P-CHAT-03/AC-57: ctrl+enter embeds a newline before sending."""
    app, _transport = _make_app(tmp_path, monkeypatch, [_text_sse("ok")])

    async def scenario() -> None:
        async with app.run_test(size=(80, 24)) as pilot:
            inp = app.chat.query_one("#input", ChatInput)
            inp.focus()
            await _type(pilot, "line1")
            await pilot.press("ctrl+enter")
            await _type(pilot, "line2")
            assert inp.text == "line1\nline2"
            await pilot.press("enter")

            def done() -> bool:
                return app.session is not None and any(
                    m.get("content") == "ok" for m in app.session.messages
                )

            await _wait_until(pilot, done)
            assert app.session is not None
            user = [m for m in app.session.messages if m.get("role") == "user"]
            assert user[-1]["content"] == "line1\nline2"

    asyncio.run(scenario())


async def _palette_open(pilot: Any) -> None:
    await pilot.press("ctrl+p")
    await pilot.pause()
    await pilot.pause()


async def _palette_run(pilot: Any, query: str) -> None:
    await _palette_open(pilot)
    await _type(pilot, query)
    await pilot.pause()
    await pilot.pause()
    await pilot.press("enter")
    await pilot.pause()


def test_pilot_palette_new_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P-PAL-01: palette 'new session' closes to empty chat, focus #input."""
    app, _transport = _make_app(tmp_path, monkeypatch, [_text_sse("hi")])

    async def scenario() -> None:
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            first_id = app.session.id if app.session else None
            await _palette_run(pilot, "new session")
            await _wait_until(
                pilot,
                lambda: app.session is not None and app.session.id != first_id,
            )
            assert "New session" in _transcript_text(app)
            assert _focused_id(app) == "input"

    asyncio.run(scenario())


def test_pilot_palette_escape_runs_nothing_and_refocuses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P-PAL-04: Esc in palette runs nothing, focus returns to #input."""
    app, _transport = _make_app(tmp_path, monkeypatch, [_text_sse("hi")])

    async def scenario() -> None:
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            first_id = app.session.id if app.session else None
            await _palette_open(pilot)
            assert type(app.screen).__name__ == "CommandPalette"
            await _type(pilot, "new session")
            await pilot.pause()
            await pilot.press("escape")
            await pilot.pause()
            assert type(app.screen).__name__ == "ChatScreen"
            assert app.session is not None and app.session.id == first_id
            assert _focused_id(app) == "input"

    asyncio.run(scenario())


def test_pilot_palette_switch_model_updates_footer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P-PAL-03/AC-15: palette switch-model hit updates footer model segment."""
    app, _transport = _make_app(tmp_path, monkeypatch, [_text_sse("hi")])

    async def scenario() -> None:
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            assert "fake-1" in _status(app)
            await _palette_run(pilot, "other-1")
            await _wait_until(pilot, lambda: "other-1" in _status(app))
            assert "other/other-1" in _status(app)

    asyncio.run(scenario())


def test_pilot_palette_cancel_turn_only_when_active(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P-PAL-02: Cancel turn hit absent idle, present mid-stream (discover)."""
    body = _text_chunks(["slow ", "stream ", "here"])
    app, _transport = _make_app(tmp_path, monkeypatch, [_slow(body, 0.5)])

    async def scenario() -> None:
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            idle_titles = [t for t, _h, _c in app.palette_items()]
            assert "Cancel turn" not in idle_titles
            await _send(pilot, app, "stream please")
            await _wait_until(pilot, lambda: "slow" in _transcript_text(app))
            active_titles = [t for t, _h, _c in app.palette_items()]
            assert "Cancel turn" in active_titles
            await _palette_open(pilot)
            assert type(app.screen).__name__ == "CommandPalette"
            await pilot.press("escape")
            await pilot.pause()
            assert type(app.screen).__name__ == "ChatScreen"
            assert _focused_id(app) == "input"
            # cleanup: abort the stream
            await pilot.press("escape")
            await _wait_until(pilot, lambda: "idle" in _status(app))

    asyncio.run(scenario())


def test_pilot_palette_switch_to_session_by_title(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P-PAL-05/AC-48: palette search hit restores the named session transcript."""
    app, _transport = _make_app(tmp_path, monkeypatch, [_text_sse("hi")])
    seeded = app.store.new_session("test", "fake-1", str(tmp_path))
    seeded.title = "fix the parser"
    seeded.messages = [{"role": "user", "content": "parser question"}]
    app.store.save(seeded)

    async def scenario() -> None:
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            await _palette_run(pilot, "fix the parser")
            await _wait_until(
                pilot,
                lambda: (
                    app.session is not None
                    and app.session.id == seeded.id
                    and "parser question" in _transcript_text(app)
                ),
            )

    asyncio.run(scenario())


def _seed_session(
    app: HernnessyApp, tmp_path: Path, title: str, updated: str, content: str
) -> str:
    session = app.store.new_session("test", "fake-1", str(tmp_path))
    session.title = title
    session.messages = [{"role": "user", "content": content}]
    app.store.save(session)
    path = app.store.root / f"{session.id}.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["updated_at"] = updated
    path.write_text(json.dumps(data), encoding="utf-8")
    app.store._entries_cache = None
    return session.id


def _seed_three(app: HernnessyApp, tmp_path: Path) -> dict[str, str]:
    # Age the auto-seeded session so seeded recency order is deterministic.
    entries = app.store.list_entries()
    for entry in entries:
        path = app.store.root / f"{entry.id}.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["updated_at"] = "2020-01-01T00:00:00+00:00"
        path.write_text(json.dumps(data), encoding="utf-8")
    app.store._entries_cache = None
    return {
        "alpha": _seed_session(
            app, tmp_path, "alpha session", "2026-01-01T00:00:00+00:00", "alpha body"
        ),
        "bravo": _seed_session(
            app, tmp_path, "bravo session", "2026-01-02T00:00:00+00:00", "bravo body"
        ),
        "charlie": _seed_session(
            app,
            tmp_path,
            "charlie session",
            "2026-01-03T00:00:00+00:00",
            "charlie body",
        ),
    }


def _table_titles(app: HernnessyApp) -> list[str]:
    table = app.screen.query_one("#session-table", DataTable)
    titles: list[str] = []
    for row in range(table.row_count):
        titles.append(str(table.get_row_at(row)[0]))
    return titles


async def _open_picker(pilot: Any, app: HernnessyApp) -> None:
    app.chat.query_one("#input", ChatInput).focus()
    await pilot.pause()
    await pilot.press("ctrl+s")
    await pilot.pause()
    await pilot.pause()


def test_pilot_picker_recency_order_and_active_marker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P-PICK-01: rows by recency with model/count columns, active marked, table focus."""
    app, _transport = _make_app(tmp_path, monkeypatch, [_text_sse("hi")])
    _seed_three(app, tmp_path)

    async def scenario() -> None:
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            await _open_picker(pilot, app)
            assert type(app.screen).__name__ == "SessionPickerScreen"
            assert _focused_id(app) == "session-table"
            titles = _table_titles(app)
            seeded = [t for t in titles if "session" in t]
            assert seeded[0].startswith("●")
            assert "charlie" in seeded[0]
            assert "bravo" in seeded[1]
            assert "alpha" in seeded[2]
            table = app.screen.query_one("#session-table", DataTable)
            assert "test/fake-1" in str(table.get_row_at(0)[1])
            detail = _plain(app.screen.query_one("#picker-detail", Static).content)
            assert "charlie" in detail

    asyncio.run(scenario())


def test_pilot_picker_switch_restores_transcript(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P-PICK-02/AC-48: down+enter closes picker, restores session, focus #input."""
    app, _transport = _make_app(tmp_path, monkeypatch, [_text_sse("hi")])
    ids = _seed_three(app, tmp_path)

    async def scenario() -> None:
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            await _open_picker(pilot, app)
            await pilot.press("down")
            await pilot.pause()
            await pilot.press("enter")
            await _wait_until(
                pilot,
                lambda: (
                    app.session is not None
                    and app.session.id == ids["bravo"]
                    and "bravo body" in _transcript_text(app)
                ),
            )
            assert type(app.screen).__name__ == "ChatScreen"
            assert _focused_id(app) == "input"

    asyncio.run(scenario())


def test_pilot_picker_filter_narrows_and_esc_restores(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P-PICK-03: '/' filter narrows live; Esc clears+refocuses; Esc closes, draft kept."""
    app, _transport = _make_app(tmp_path, monkeypatch, [_text_sse("hi")])
    _seed_three(app, tmp_path)

    async def scenario() -> None:
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            await _type(pilot, "my draft")
            await _open_picker(pilot, app)
            await pilot.press("slash")
            await pilot.pause()
            assert _focused_id(app) == "picker-filter"
            await _type(pilot, "bravo")
            await pilot.pause()
            titles = _table_titles(app)
            assert len(titles) == 1
            assert "bravo" in titles[0]
            await pilot.press("escape")
            await pilot.pause()
            assert _focused_id(app) == "session-table"
            assert len(_table_titles(app)) >= 3
            await pilot.press("escape")
            await pilot.pause()
            assert type(app.screen).__name__ == "ChatScreen"
            inp = app.chat.query_one("#input", ChatInput)
            assert inp.text == "my draft"

    asyncio.run(scenario())


def test_pilot_picker_empty_then_new_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P-PICK-06: empty data dir shows 'No sessions yet'; n lands in empty chat."""
    app, _transport = _make_app(
        tmp_path, monkeypatch, [_text_sse("hi")], seed_session=False
    )

    async def scenario() -> None:
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            await pilot.press("ctrl+s")
            await pilot.pause()
            empty = _plain(app.screen.query_one("#picker-empty", Static).content)
            assert "No sessions yet" in empty
            await pilot.press("n")
            await pilot.pause()
            assert type(app.screen).__name__ == "ChatScreen"
            assert app.session is not None
            assert "New session" in _transcript_text(app)

    asyncio.run(scenario())


def test_pilot_picker_newer_schema_fails_safely(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P-PICK-08/AC-50: newer-schema session listed, detail errors, file untouched."""
    app, _transport = _make_app(tmp_path, monkeypatch, [_text_sse("hi")])
    app.store.root.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema_version": 99,
        "id": "future",
        "title": "From tomorrow",
        "created_at": "2026-01-01T00:00:00+00:00",
        "updated_at": "2026-01-01T00:00:00+00:00",
        "profile": "p",
        "model": "m",
        "workspace_root": ".",
        "messages": [],
    }
    future_path = app.store.root / "future.json"
    future_path.write_text(json.dumps(payload), encoding="utf-8")
    before = future_path.read_text(encoding="utf-8")

    async def scenario() -> None:
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            await _open_picker(pilot, app)
            titles = _table_titles(app)
            assert any("From tomorrow" in t and "!" in t for t in titles)
            table = app.screen.query_one("#session-table", DataTable)
            table.move_cursor(row=table.row_count - 1)
            await pilot.pause()
            detail = _plain(app.screen.query_one("#picker-detail", Static).content)
            assert "cannot open" in detail
            assert "v99" in detail
            await pilot.press("enter")
            await pilot.pause()
            assert type(app.screen).__name__ == "SessionPickerScreen"
            assert future_path.read_text(encoding="utf-8") == before

    asyncio.run(scenario())


def test_pilot_picker_rename_commit_cancel_and_empty_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P-PICK-04/AC-49: rename commits, Esc cancels, empty title rejected inline."""
    from textual.widgets import Input

    app, _transport = _make_app(tmp_path, monkeypatch, [_text_sse("hi")])
    ids = _seed_three(app, tmp_path)

    async def scenario() -> None:
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            await _open_picker(pilot, app)
            await pilot.press("down")  # charlie -> bravo
            await pilot.pause()
            await pilot.press("r")
            await pilot.pause()
            assert _focused_id(app) == "picker-rename"
            inp = app.screen.query_one("#picker-rename", Input)
            inp.value = ""
            await _type(pilot, "renamed bravo")
            await pilot.press("enter")
            await pilot.pause()
            assert app.store.load(ids["bravo"]).title == "renamed bravo"
            # empty rename rejected, still editing
            await pilot.press("down")
            await pilot.pause()
            await pilot.press("r")
            await pilot.pause()
            inp.value = ""
            await pilot.press("enter")
            await pilot.pause()
            detail = _plain(app.screen.query_one("#picker-detail", Static).content)
            assert "title must not be empty" in detail
            await pilot.press("escape")
            await pilot.pause()
            assert _focused_id(app) == "session-table"
            assert app.store.load(ids["bravo"]).title == "renamed bravo"

    asyncio.run(scenario())


def test_pilot_picker_delete_confirm_cancel_then_confirm(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P-PICK-05/AC-49: delete needs confirm; Cancel keeps row, confirm removes it."""
    app, _transport = _make_app(tmp_path, monkeypatch, [_text_sse("hi")])
    ids = _seed_three(app, tmp_path)

    async def scenario() -> None:
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            await _open_picker(pilot, app)
            # cursor starts on charlie (most recent seeded)
            await pilot.press("d")
            await pilot.pause()
            assert type(app.screen).__name__ == "ConfirmModal"
            assert _focused_id(app) == "confirm-cancel"
            await pilot.press("escape")
            await pilot.pause()
            assert any("charlie" in t for t in _table_titles(app))
            await pilot.press("d")
            await pilot.pause()
            await pilot.press("tab")
            await pilot.pause()
            assert _focused_id(app) == "confirm-accept"
            await pilot.press("enter")
            await pilot.pause()
            assert not any("charlie" in t for t in _table_titles(app))
            assert ids["charlie"] not in [e.id for e in app.store.list_entries()]

    asyncio.run(scenario())


async def _open_settings(pilot: Any, app: HernnessyApp) -> None:
    app.open_settings()
    await pilot.pause()
    await pilot.pause()


def test_pilot_settings_invalid_timeout_blocks_save(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P-SET-02/AC-66: non-integer timeout blocks save, names field+expected type."""
    app, _transport = _make_app(tmp_path, monkeypatch, [_text_sse("hi")])

    async def scenario() -> None:
        async with app.run_test(size=(80, 24)) as pilot:
            await _open_settings(pilot, app)
            from textual.widgets import Input

            field = app.screen.query_one("#set-timeout", Input)
            field.value = "abc"
            await pilot.press("ctrl+s")
            await pilot.pause()
            status = _plain(app.screen.query_one("#settings-status", Static).content)
            assert "timeout" in status
            assert "integer" in status
            assert field.has_class("-invalid")
            assert type(app.screen).__name__ == "SettingsScreen"

    asyncio.run(scenario())


def test_pilot_settings_env_status_set_and_no_key_field(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P-SET-04/AC-67: env set shown as text; no widget holds the key value."""
    from textual.widgets import Input

    app, _transport = _make_app(
        tmp_path, monkeypatch, [_text_sse("hi")], api_key="sk-canary-123"
    )

    async def scenario() -> None:
        async with app.run_test(size=(80, 24)) as pilot:
            await _open_settings(pilot, app)
            status = _plain(app.screen.query_one("#set-api-key-status", Static).content)
            assert status == "env: set"
            env_field = app.screen.query_one("#set-api-key-env", Input)
            assert env_field.value == "TEST_KEY"
            for widget in app.screen.query(Input):
                assert widget.value != "sk-canary-123"

    asyncio.run(scenario())


def test_pilot_settings_env_missing_status(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P-SET-04: unset env var shows MISSING in Provider tab."""
    app, _transport = _make_app(tmp_path, monkeypatch, [_text_sse("hi")], api_key=None)

    async def scenario() -> None:
        async with app.run_test(size=(80, 24)) as pilot:
            await _open_settings(pilot, app)
            status = _plain(app.screen.query_one("#set-api-key-status", Static).content)
            assert "MISSING" in status

    asyncio.run(scenario())


def test_pilot_settings_save_model_updates_footer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P-SET-03/09 + AC-15: valid ctrl+s saves (no picker), footer shows new model."""
    from textual.widgets import Input

    app, _transport = _make_app(tmp_path, monkeypatch, [_text_sse("hi")])

    async def scenario() -> None:
        async with app.run_test(size=(80, 24)) as pilot:
            await _open_settings(pilot, app)
            model_field = app.screen.query_one("#set-model", Input)
            model_field.value = "new-max-1"
            await pilot.press("ctrl+s")
            await pilot.pause()
            await pilot.pause()
            assert type(app.screen).__name__ == "SettingsScreen"
            status = _plain(app.screen.query_one("#settings-status", Static).content)
            assert "saved" in status
            await pilot.press("escape")
            await pilot.pause()
            assert type(app.screen).__name__ == "ChatScreen"
            assert "new-max-1" in _status(app)
            cfg = (tmp_path / ".hernnessy" / "config.toml").read_text(encoding="utf-8")
            assert "new-max-1" in cfg
            assert "sk-test" not in cfg

    asyncio.run(scenario())


def test_pilot_settings_effective_config_tags_project_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P-SET-08/AC-65: effective-config readout tags the project source."""
    app, _transport = _make_app(tmp_path, monkeypatch, [_text_sse("hi")])

    async def scenario() -> None:
        async with app.run_test(size=(80, 24)) as pilot:
            await _open_settings(pilot, app)
            text = _plain(
                app.screen.query_one("#effective-config-text", Static).content
            )
            assert "[project]" in text
            assert "providers.test" in text

    asyncio.run(scenario())


def test_pilot_settings_tab_switching(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P-SET-01: right arrows on tab bar move Provider -> Tools -> Permissions."""
    from textual.widgets import TabbedContent

    app, _transport = _make_app(tmp_path, monkeypatch, [_text_sse("hi")])

    async def scenario() -> None:
        async with app.run_test(size=(80, 24)) as pilot:
            await _open_settings(pilot, app)
            tabs = app.screen.query_one("#settings-tabs", TabbedContent)
            assert tabs.active == "tab-provider"
            await pilot.press("right")
            await pilot.pause()
            await pilot.press("right")
            await pilot.pause()
            assert tabs.active == "tab-permissions"

    asyncio.run(scenario())


def test_pilot_help_types_question_mark_in_input(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P-HLP-02: '?' typed in #input inserts the character, opens nothing."""
    app, _transport = _make_app(tmp_path, monkeypatch, [_text_sse("hi")])

    async def scenario() -> None:
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            inp = app.chat.query_one("#input", ChatInput)
            inp.focus()
            await pilot.press("?")
            await pilot.pause()
            assert inp.text == "?"
            assert type(app.screen).__name__ == "ChatScreen"

    asyncio.run(scenario())


def test_pilot_help_from_transcript_and_escape_refocuses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P-HLP-01: '?' from transcript opens help; Esc returns focus to transcript."""
    app, _transport = _make_app(tmp_path, monkeypatch, [_text_sse("hi")])

    async def scenario() -> None:
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            app.chat.query_one("#transcript").focus()
            await pilot.pause()
            await pilot.press("?")
            await pilot.pause()
            assert type(app.screen).__name__ == "HelpModal"
            text = _screen_text(app)
            assert "Global" in text
            assert "ctrl+p" in text
            await pilot.press("escape")
            await pilot.pause()
            assert type(app.screen).__name__ == "ChatScreen"
            assert _focused_id(app) == "transcript"

    asyncio.run(scenario())


def test_pilot_q_types_in_input(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P-CNF-03: 'q' typed in #input is prompt text; app stays alive."""
    app, _transport = _make_app(tmp_path, monkeypatch, [_text_sse("hi")])

    async def scenario() -> None:
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            inp = app.chat.query_one("#input", ChatInput)
            inp.focus()
            await pilot.press("q")
            await pilot.pause()
            assert inp.text == "q"
            assert app.is_running

    asyncio.run(scenario())


def test_pilot_quit_idle_from_transcript_exits_without_confirm(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P-CNF-02: idle 'q' from transcript exits immediately, no confirm modal."""
    app, _transport = _make_app(tmp_path, monkeypatch, [_text_sse("hi")])

    async def scenario() -> None:
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            app.chat.query_one("#transcript").focus()
            await pilot.pause()
            await pilot.press("q")
            await asyncio.sleep(0.3)
            assert not app.is_running

    asyncio.run(scenario())


def test_pilot_quit_while_streaming_confirm_stay_keeps_turn(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P-CNF-01 (stay half): confirm appears with safe focus; Esc keeps streaming."""
    body = _text_chunks(["slow ", "stream ", "here ", "now"])
    app, _transport = _make_app(tmp_path, monkeypatch, [_slow(body, 0.5)])

    async def scenario() -> None:
        async with app.run_test(size=(80, 24)) as pilot:
            await _send(pilot, app, "stream please")
            await _wait_until(pilot, lambda: "slow" in _transcript_text(app))
            app.chat.query_one("#transcript").focus()
            await pilot.pause()
            await pilot.press("q")
            await pilot.pause()
            assert type(app.screen).__name__ == "ConfirmModal"
            title = _plain(app.screen.query_one("#confirm-title", Static).content)
            assert "Quit while a turn is running?" in title
            assert _focused_id(app) == "confirm-cancel"
            await pilot.press("escape")
            await pilot.pause()
            assert type(app.screen).__name__ == "ChatScreen"
            assert app.is_running
            assert "streaming" in _status(app) or "idle" not in _status(app)
            # cleanup: focus input and abort
            app.chat.query_one("#input", ChatInput).focus()
            await pilot.press("escape")
            await _wait_until(pilot, lambda: "idle" in _status(app))

    asyncio.run(scenario())


def test_pilot_chat_calling_placeholder_no_partial_block(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P-CHAT-06/AC-60: args streaming -> 'calling <tool>…' status, no block/no '{'."""
    (tmp_path / "a.txt").write_text("payload\n", encoding="utf-8")
    args_fragments = ['{"path": ', '"a.txt"}']
    body = _tool_fragments_sse("read_file", args_fragments)
    app, _transport = _make_app(
        tmp_path, monkeypatch, [_slow(body, 0.4), _text_sse("read it")]
    )

    async def scenario() -> None:
        async with app.run_test(size=(80, 24)) as pilot:
            await _send(pilot, app, "read the file")
            await _wait_until(pilot, lambda: "calling" in _status(app))
            assert "calling read_file…" in _status(app)
            assert len(app.chat.query("#transcript Collapsible")) == 0
            assert "{" not in _transcript_text(app)
            await _wait_until(
                pilot,
                lambda: (
                    app.session is not None
                    and any(m.get("content") == "read it" for m in app.session.messages)
                ),
            )
            blocks = app.chat.query("#transcript Collapsible")
            assert len(blocks) == 1
            assert "done" in str(cast(Any, blocks.first()).title)

    asyncio.run(scenario())


def test_pilot_chat_context_limit_blocks_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P-CHAT-13/E14/AC-12: tiny context budget -> guidance error, no request sent."""
    app, transport = _make_app(
        tmp_path,
        monkeypatch,
        [_text_sse("never")],
        config_extra="context_limit = 10\n",
    )

    async def scenario() -> None:
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            inp = app.chat.query_one("#input", ChatInput)
            inp.text = "x" * 500
            await pilot.press("enter")
            await _wait_until(
                pilot, lambda: "Context limit reached" in _transcript_text(app)
            )
            assert transport.captured == []
            assert "idle" in _status(app)

    asyncio.run(scenario())


def test_pilot_chat_malformed_markdown_does_not_crash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P-CHAT-12/AC-54: malformed Markdown renders text, app stays alive idle."""
    bad = "# \n```\nunclosed fence <b>x</b>"
    app, _transport = _make_app(tmp_path, monkeypatch, [_text_sse(bad)])

    async def scenario() -> None:
        async with app.run_test(size=(80, 24)) as pilot:
            await _send(pilot, app, "show markdown")
            await _wait_until(
                pilot,
                lambda: (
                    "idle" in _status(app)
                    and app.session is not None
                    and any(m.get("content") == bad for m in app.session.messages)
                ),
            )
            assert app.is_running
            assert "unclosed fence" in _transcript_text(app)

    asyncio.run(scenario())


def test_pilot_chat_retry_then_success(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P-CHAT-14/AC-10: 500 twice then success; attempts visible in debug buffer."""
    app, transport = _make_app(
        tmp_path,
        monkeypatch,
        [
            ([], 0.0, 500, b"boom"),
            ([], 0.0, 500, b"boom again"),
            _text_sse("recovered"),
        ],
    )

    async def scenario() -> None:
        async with app.run_test(size=(80, 24)) as pilot:
            await _send(pilot, app, "hi")
            await _wait_until(
                pilot,
                lambda: (
                    app.session is not None
                    and any(
                        m.get("content") == "recovered" for m in app.session.messages
                    )
                ),
                timeout=15.0,
            )
            assert len(transport.captured) == 3
            assert any("retrying" in line for line in app._debug_buffer)

    asyncio.run(scenario())


def test_pilot_chat_transcript_cursor_toggles_tool_block(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P-CHAT-10/AC-55: transcript cursor + enter expands/collapses tool block."""
    from textual.widgets import Collapsible

    (tmp_path / "a.txt").write_text("payload\n", encoding="utf-8")
    args = json.dumps({"path": "a.txt"})
    app, _transport = _make_app(
        tmp_path, monkeypatch, [_tool_sse("read_file", args), _text_sse("done")]
    )

    async def scenario() -> None:
        async with app.run_test(size=(80, 24)) as pilot:
            await _send(pilot, app, "read it")
            await _wait_until(
                pilot,
                lambda: (
                    app.session is not None
                    and any(m.get("content") == "done" for m in app.session.messages)
                ),
            )
            transcript = app.chat.query_one("#transcript")
            transcript.focus()
            await pilot.pause()
            for _ in range(3):
                await pilot.press("down")
                await pilot.pause()
            blocks = app.chat.query("#transcript Collapsible")
            assert len(blocks) == 1
            block = blocks.first()  # type: ignore[attr-defined]
            assert isinstance(block, Collapsible)
            assert block.has_class("-cursor")
            assert block.collapsed is True
            await pilot.press("enter")
            await pilot.pause()
            assert block.collapsed is False
            await pilot.press("enter")
            await pilot.pause()
            assert block.collapsed is True

    asyncio.run(scenario())


def test_pilot_chat_tool_interrupt_confirm_marks_interrupted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P-CHAT-09/AC-7: Esc during tool -> confirm -> terminated, block interrupted."""
    args = json.dumps({"command": "sleep 30"})
    app, _transport = _make_app(tmp_path, monkeypatch, [_tool_sse("shell", args)])

    async def scenario() -> None:
        async with app.run_test(size=(80, 24)) as pilot:
            await _send(pilot, app, "sleep")
            await _wait_modal(pilot, app)
            await pilot.press("right")
            await pilot.pause()
            assert _focused_id(app) == "btn-approve-once"
            await pilot.press("enter")
            await _wait_until(pilot, lambda: "running tool" in _status(app))
            await pilot.press("escape")
            await pilot.pause()
            assert type(app.screen).__name__ == "ConfirmModal"
            assert _focused_id(app) == "confirm-cancel"
            await pilot.press("tab")
            await pilot.pause()
            assert _focused_id(app) == "confirm-accept"
            await pilot.press("enter")

            def interrupted() -> bool:
                return app.session is not None and any(
                    m.get("role") == "tool" and m.get("status") == "interrupted"
                    for m in app.session.messages
                )

            await _wait_until(pilot, interrupted)
            assert "interrupted" in _transcript_text(app)

    asyncio.run(scenario())


def test_pilot_approval_long_command_pagedown_scrolls_detail(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P-APR-05/AC-62: pagedown from button focus scrolls approval detail."""
    from textual.containers import VerticalScroll

    command = "; ".join(f"echo line{i}" for i in range(200))
    args = json.dumps({"command": command})
    app, _transport = _make_app(
        tmp_path, monkeypatch, [_tool_sse("shell", args), _text_sse("skipped")]
    )

    async def scenario() -> None:
        async with app.run_test(size=(80, 24)) as pilot:
            await _send(pilot, app, "run many")
            await _wait_modal(pilot, app)
            detail_text = _plain(
                app.screen.query_one("#approval-detail-text", Static).content
            )
            assert "line199" in detail_text
            detail = app.screen.query_one("#approval-detail", VerticalScroll)
            before = detail.scroll_y
            for _ in range(3):
                await pilot.press("pagedown")
                await pilot.pause()
            assert detail.scroll_y > before
            await pilot.press("escape")
            await _wait_until(pilot, lambda: "idle" in _status(app))

    asyncio.run(scenario())


def test_pilot_approval_edit_detail_shows_diff_lines(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P-APR-06: edit approval detail carries '- old' / '+ new' lines."""
    (tmp_path / "target.txt").write_text("old line\nkeep\n", encoding="utf-8")
    args = json.dumps({"path": "target.txt", "old": "old line", "new": "new line"})
    app, _transport = _make_app(
        tmp_path, monkeypatch, [_tool_sse("edit_file", args), _text_sse("skipped")]
    )

    async def scenario() -> None:
        async with app.run_test(size=(80, 24)) as pilot:
            await _send(pilot, app, "edit it")
            await _wait_modal(pilot, app)
            detail = _plain(
                app.screen.query_one("#approval-detail-text", Static).content
            )
            assert "- old line" in detail
            assert "+ new line" in detail
            await pilot.press("escape")
            await _wait_until(pilot, lambda: "idle" in _status(app))
            assert (tmp_path / "target.txt").read_text(encoding="utf-8") == (
                "old line\nkeep\n"
            )

    asyncio.run(scenario())


def test_pilot_picker_filter_no_match_detail(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P-PICK-07/E7: filter matching nothing shows no-match detail; Esc recovers."""
    app, _transport = _make_app(tmp_path, monkeypatch, [_text_sse("hi")])
    _seed_three(app, tmp_path)

    async def scenario() -> None:
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            await _open_picker(pilot, app)
            await pilot.press("slash")
            await pilot.pause()
            await _type(pilot, "zzzz")
            await pilot.pause()
            empty = _plain(app.screen.query_one("#picker-empty", Static).content)
            assert 'No sessions match "zzzz"' in empty
            await pilot.press("escape")
            await pilot.pause()
            assert _focused_id(app) == "session-table"
            assert len(_table_titles(app)) >= 3

    asyncio.run(scenario())


def test_pilot_settings_dirty_escape_confirm_flow(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P-SET-05: dirty Esc -> discard confirm; cancel keeps edits, confirm discards."""
    from textual.widgets import Input

    app, _transport = _make_app(tmp_path, monkeypatch, [_text_sse("hi")])

    async def scenario() -> None:
        async with app.run_test(size=(80, 24)) as pilot:
            await _open_settings(pilot, app)
            model_field = app.screen.query_one("#set-model", Input)
            model_field.value = "unsaved-model"
            await pilot.press("escape")
            await pilot.pause()
            assert type(app.screen).__name__ == "ConfirmModal"
            assert _focused_id(app) == "confirm-cancel"
            await pilot.press("escape")
            await pilot.pause()
            assert type(app.screen).__name__ == "SettingsScreen"
            assert model_field.value == "unsaved-model"
            await pilot.press("escape")
            await pilot.pause()
            await pilot.press("tab")
            await pilot.pause()
            await pilot.press("enter")
            await pilot.pause()
            assert type(app.screen).__name__ == "ChatScreen"
            assert "fake-1" in _status(app)

    asyncio.run(scenario())


def test_pilot_settings_theme_and_reduce_motion_apply(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P-SET-06/NFR-11: high-contrast theme + reduce-motion save and apply live."""
    from textual.widgets import Select, Switch

    app, _transport = _make_app(tmp_path, monkeypatch, [_text_sse("hi")])

    async def scenario() -> None:
        async with app.run_test(size=(80, 24)) as pilot:
            await _open_settings(pilot, app)
            for _ in range(4):
                await pilot.press("right")
                await pilot.pause()
            theme_select = app.screen.query_one("#set-theme", Select)
            theme_select.value = "hernnessy-high-contrast"
            motion = app.screen.query_one("#set-reduce-motion", Switch)
            motion.value = True
            await pilot.press("ctrl+s")
            await pilot.pause()
            await pilot.pause()
            assert app.theme == "hernnessy-high-contrast"
            assert app.reduce_motion is True
            await pilot.press("escape")
            await pilot.pause()

    asyncio.run(scenario())


def test_pilot_settings_delete_remembered_rule_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P-SET-07/AC-37: remembered rule deletable (confirm+save); config rule read-only."""
    from hernnessy.permissions import Rule

    app, _transport = _make_app(tmp_path, monkeypatch, [_text_sse("hi")])
    app.loaded.project_rules.append(Rule("shell", "git *", "allow", source="config"))
    app.loaded.remembered_rules.append(
        Rule("shell", "echo hello", "allow", source="remembered", scope="project")
    )

    async def scenario() -> None:
        async with app.run_test(size=(80, 24)) as pilot:
            await _open_settings(pilot, app)
            from textual.widgets import Button, DataTable

            for _ in range(2):
                await pilot.press("right")
                await pilot.pause()
            table = app.screen.query_one("#rules-table", DataTable)
            assert table.row_count == 2
            delete_btn = app.screen.query_one("#btn-delete-rule", Button)
            table.move_cursor(row=0)
            await pilot.pause()
            assert delete_btn.disabled is True
            table.move_cursor(row=1)
            await pilot.pause()
            assert delete_btn.disabled is False
            await pilot.click("#btn-delete-rule")
            await pilot.pause()
            assert type(app.screen).__name__ == "ConfirmModal"
            await pilot.press("tab")
            await pilot.pause()
            await pilot.press("enter")
            await pilot.pause()
            assert table.row_count == 1
            await pilot.press("ctrl+s")
            await pilot.pause()
            await pilot.pause()
            resources = [r.resource for r in app.loaded.remembered_rules]
            assert "echo hello" not in resources

    asyncio.run(scenario())


def test_pilot_history_up_down_recalls_prompts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P-CHAT-04/AC-58: up/up/down/down in empty input walks sent prompts."""
    app, _transport = _make_app(
        tmp_path, monkeypatch, [_text_sse("one"), _text_sse("two")]
    )

    async def scenario() -> None:
        async with app.run_test(size=(80, 24)) as pilot:
            await _send(pilot, app, "first prompt")
            await _wait_until(
                pilot,
                lambda: (
                    app.session is not None
                    and any(m.get("content") == "one" for m in app.session.messages)
                ),
            )
            await _send(pilot, app, "second prompt")
            await _wait_until(
                pilot,
                lambda: (
                    app.session is not None
                    and any(m.get("content") == "two" for m in app.session.messages)
                ),
            )
            inp = app.chat.query_one("#input", ChatInput)
            assert inp.text == ""
            await pilot.press("up")
            assert inp.text == "second prompt"
            await pilot.press("up")
            assert inp.text == "first prompt"
            await pilot.press("down")
            assert inp.text == "second prompt"
            await pilot.press("down")
            assert inp.text == ""

    asyncio.run(scenario())


def test_pilot_streaming_input_editable_but_send_blocked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P-CHAT-05/AC-4: typing works mid-stream; Enter is blocked, not queued."""
    body = _text_chunks(["aaa ", "bbb ", "ccc"])
    app, transport = _make_app(tmp_path, monkeypatch, [_slow(body, 0.4)])

    async def scenario() -> None:
        async with app.run_test(size=(80, 24)) as pilot:
            await _send(pilot, app, "stream please")
            await _wait_until(pilot, lambda: "aaa" in _transcript_text(app))
            assert "streaming" in _status(app)
            await _type(pilot, "draft")
            inp = app.chat.query_one("#input", ChatInput)
            assert inp.text == "draft"
            await pilot.press("enter")
            await pilot.pause()
            assert inp.text == "draft"
            assert "turn in progress" in _status(app)
            assert len(transport.captured) == 1

            def done() -> bool:
                return app.session is not None and any(
                    m.get("content") == "aaa bbb ccc" for m in app.session.messages
                )

            await _wait_until(pilot, done)
            assert len(transport.captured) == 1

    asyncio.run(scenario())


def _modal_open(app: HernnessyApp, wid: str) -> bool:
    try:
        app.screen.query_one(wid)
        return True
    except Exception:  # noqa: BLE001 - query miss means modal not up yet
        return False


async def _wait_modal(pilot: Any, app: HernnessyApp, wid: str = "#btn-deny") -> None:
    await _wait_until(pilot, lambda: _modal_open(app, wid))


def _screen_text(app: HernnessyApp) -> str:
    parts: list[str] = []
    for widget in app.screen.query(Static):
        parts.append(_plain(widget.content))
    return "\n".join(parts)


def test_pilot_approval_deny_focus_rule_and_esc(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P-APR-01/02 + AC-31/34/61: deny focused, meta names rule, Esc denies, no run."""
    args = json.dumps({"command": "touch should-not-exist.txt"})
    app, transport = _make_app(
        tmp_path,
        monkeypatch,
        [_tool_sse("shell", args), _text_sse("understood, skipped")],
    )

    async def scenario() -> None:
        async with app.run_test(size=(80, 24)) as pilot:
            await _send(pilot, app, "touch the file")
            await _wait_modal(pilot, app)
            assert _focused_id(app) == "btn-deny"
            assert "waiting approval" in _status(app)
            meta = _plain(app.screen.query_one("#approval-meta", Static).content)
            assert "shell" in meta
            assert "rule:" in meta
            detail = _plain(
                app.screen.query_one("#approval-detail-text", Static).content
            )
            assert "touch should-not-exist.txt" in detail
            assert "cwd:" in detail
            await pilot.press("escape")

            def denied() -> bool:
                return (
                    app.session is not None
                    and any(
                        m.get("role") == "tool" and m.get("status") == "denied"
                        for m in app.session.messages
                    )
                    and "idle" in _status(app)
                )

            await _wait_until(pilot, denied)
            assert not (tmp_path / "should-not-exist.txt").exists()
            assert "denied" in _transcript_text(app)
            assert len(transport.captured) == 2
            second = transport.captured[1]["messages"]
            assert any(
                m.get("role") == "tool" and "Denied" in m.get("content", "")
                for m in second
            )
            assert _focused_id(app) == "input"

    asyncio.run(scenario())


def test_pilot_approval_always_allow_persists_project_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P-APR-04/AC-35: always-allow persists per-project; next identical call auto-runs."""
    args = json.dumps({"command": "echo hello"})
    app, transport = _make_app(
        tmp_path,
        monkeypatch,
        [
            _tool_sse("shell", args),
            _text_sse("first done"),
            _tool_sse("shell", args, call_id="call_2"),
            _text_sse("second done"),
        ],
    )

    async def scenario() -> None:
        async with app.run_test(size=(80, 24)) as pilot:
            await _send(pilot, app, "say hello")
            await _wait_modal(pilot, app)
            await pilot.press("left")
            await pilot.pause()
            assert _focused_id(app) == "btn-always-allow"
            await pilot.press("enter")
            await _wait_until(
                pilot,
                lambda: (
                    app.session is not None
                    and any(
                        m.get("content") == "first done" for m in app.session.messages
                    )
                ),
            )
            perms = tmp_path / ".hernnessy" / "permissions.toml"
            assert perms.exists()
            assert "echo hello" in perms.read_text(encoding="utf-8")
            global_perms = tmp_path / "xdg-config" / "hernnessy" / "permissions.toml"
            assert not global_perms.exists()
            await _send(pilot, app, "say hello again")
            await _wait_until(
                pilot,
                lambda: (
                    app.session is not None
                    and any(
                        m.get("content") == "second done" for m in app.session.messages
                    )
                ),
            )
            assert len(transport.captured) == 4

    asyncio.run(scenario())


def test_pilot_approval_tab_cycle_stays_in_modal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P-APR-03/AC-61: tab cycling never leaves the approval modal."""
    args = json.dumps({"command": "echo hi"})
    app, _transport = _make_app(
        tmp_path, monkeypatch, [_tool_sse("shell", args), _text_sse("skipped")]
    )
    modal_ids = {
        "approval-detail",
        "btn-approve-once",
        "btn-always-allow",
        "btn-deny",
    }

    async def scenario() -> None:
        async with app.run_test(size=(80, 24)) as pilot:
            await _send(pilot, app, "say hi")
            await _wait_modal(pilot, app)
            for _ in range(4):
                await pilot.press("tab")
                await pilot.pause()
                assert _focused_id(app) in modal_ids
            await pilot.press("escape")
            await _wait_until(pilot, lambda: "idle" in _status(app))

    asyncio.run(scenario())


def test_pilot_palette_blocked_under_approval_modal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P-PAL-06/AC-61: ctrl+p under approval modal does not open palette."""
    args = json.dumps({"command": "echo hi"})
    app, _transport = _make_app(
        tmp_path, monkeypatch, [_tool_sse("shell", args), _text_sse("skipped")]
    )

    async def scenario() -> None:
        async with app.run_test(size=(80, 24)) as pilot:
            await _send(pilot, app, "say hi")
            await _wait_modal(pilot, app)
            await pilot.press("ctrl+p")
            await pilot.pause()
            assert type(app.screen).__name__ == "ApprovalModal"
            assert _focused_id(app) == "btn-deny"
            await pilot.press("escape")
            await _wait_until(pilot, lambda: "idle" in _status(app))

    asyncio.run(scenario())


def test_pilot_abort_streaming_then_next_prompt_works(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P-CHAT-08/AC-6/8: Esc aborts stream, partial marked aborted, next turn works."""
    body = _text_chunks(["part1 ", "part2 ", "part3 ", "part4"])
    app, _transport = _make_app(
        tmp_path, monkeypatch, [_slow(body, 0.5), _text_sse("second reply")]
    )

    async def scenario() -> None:
        async with app.run_test(size=(80, 24)) as pilot:
            await _send(pilot, app, "start streaming")
            await _wait_until(pilot, lambda: "part1" in _transcript_text(app))
            await pilot.press("escape")

            def aborted() -> bool:
                return (
                    "idle" in _status(app)
                    and app.session is not None
                    and any(
                        m.get("role") == "assistant" and m.get("status") == "aborted"
                        for m in app.session.messages
                    )
                )

            await _wait_until(pilot, aborted)
            assert "assistant (aborted)" in _transcript_text(app)
            await _send(pilot, app, "again")
            await _wait_until(
                pilot,
                lambda: (
                    app.session is not None
                    and any(
                        m.get("content") == "second reply" for m in app.session.messages
                    )
                ),
            )

    asyncio.run(scenario())


def test_pilot_scroll_up_midstream_shows_jump_to_latest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P-CHAT-07/AC-56: page-up mid-stream sticks; jump button appears and works."""
    parts = [f"line{i:02d} word\n\n" for i in range(30)]
    body = _text_chunks(parts)
    app, _transport = _make_app(tmp_path, monkeypatch, [_slow(body, 0.15)])

    async def scenario() -> None:
        async with app.run_test(size=(80, 24)) as pilot:
            await _send(pilot, app, "stream many lines")
            await _wait_until(pilot, lambda: "line19" in _transcript_text(app))
            await pilot.press("pageup")
            await pilot.pause()
            await pilot.press("pageup")
            await pilot.pause()
            await _wait_until(pilot, lambda: app.chat.jump_visible())
            transcript = app.chat.query_one("#transcript")
            assert not transcript.is_vertical_scroll_end
            await pilot.click("#jump-latest")
            await pilot.pause()
            assert transcript.is_vertical_scroll_end
            assert _focused_id(app) == "input"
            await _wait_until(
                pilot,
                lambda: (
                    app.session is not None
                    and any(
                        "line29" in str(m.get("content", ""))
                        for m in app.session.messages
                    )
                ),
            )
            assert "line29" in _transcript_text(app)

    asyncio.run(scenario())


def test_pilot_debug_drawer_toggle_and_redaction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-32/AC-64: ctrl+d opens drawer; canary secret never reaches the log."""
    app, _transport = _make_app(tmp_path, monkeypatch, [_text_sse("done")])

    async def scenario() -> None:
        async with app.run_test(size=(80, 24)) as pilot:
            await _send(pilot, app, "hello sk-test")
            await _wait_until(
                pilot,
                lambda: (
                    app.session is not None
                    and any(m.get("content") == "done" for m in app.session.messages)
                ),
            )
            await pilot.press("ctrl+d")
            await pilot.pause()
            drawer = app.chat.query_one("#debug-drawer")
            assert drawer.styles.display != "none"
            joined = "\n".join(app._debug_buffer)
            assert "sk-test" not in joined
            assert "request body" in joined or "POST" in joined
            await pilot.press("ctrl+d")
            await pilot.pause()
            assert drawer.styles.display == "none"

    asyncio.run(scenario())


def test_pilot_larger_terminal_grows_transcript_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC-53: extra rows go to the transcript; chat chrome stays usable."""
    app, _transport = _make_app(tmp_path, monkeypatch, [_text_sse("hi")])

    async def scenario() -> None:
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            small_height = app.chat.query_one("#transcript").size.height
            await pilot.resize_terminal(120, 40)
            await pilot.pause()
            large_height = app.chat.query_one("#transcript").size.height
            assert large_height > small_height
            for wid in ("#title-bar", "#input", "#status-bar"):
                assert app.chat.query_one(wid).styles.display != "none"

    asyncio.run(scenario())


def test_pilot_approval_has_no_timeout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P-APR-07/AC-33/D5: modal stays until answered; no auto-dismiss fires."""
    args = json.dumps({"command": "echo hi"})
    app, _transport = _make_app(
        tmp_path, monkeypatch, [_tool_sse("shell", args), _text_sse("skipped")]
    )

    async def scenario() -> None:
        async with app.run_test(size=(80, 24)) as pilot:
            await _send(pilot, app, "say hi")
            await _wait_modal(pilot, app)
            await asyncio.sleep(1.2)
            await pilot.pause()
            assert type(app.screen).__name__ == "ApprovalModal"
            assert _focused_id(app) == "btn-deny"
            await pilot.press("escape")
            await _wait_until(pilot, lambda: "idle" in _status(app))
            assert _focused_id(app) == "input"

    asyncio.run(scenario())
