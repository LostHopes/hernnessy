"""Hernnessy Textual application (docs/tui/agent-harness.md §§1-3, 5, 9).

Chat screen, command palette, debug drawer, too-small handling, and the
``main()`` entry point. Other screens live in ``screens.py``.
"""

from __future__ import annotations

import inspect
import os
import re
import sys
import time
from collections import deque
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any, ClassVar, cast

from rich.cells import cell_len
from rich.text import Text
from textual import events, on, work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.command import Hit, Hits, Provider
from textual.containers import Vertical, VerticalScroll
from textual.css.query import NoMatches
from textual.message import Message
from textual.screen import Screen
from textual.theme import Theme
from textual.widgets import (
    Button,
    Collapsible,
    Footer,
    Markdown,
    RichLog,
    Static,
    TextArea,
)
from textual.widgets.markdown import MarkdownStream

from hernnessy.config import ConfigError, LoadedSettings, load_settings
from hernnessy.loop import (
    ApprovalRequest,
    ErrorBlock,
    Notice,
    Runner,
    StatusChanged,
    StreamTextDelta,
    ToolBlockFinished,
    ToolBlockStarted,
    ToolOutputDelta,
    TurnFinished,
)
from hernnessy.provider import redact
from hernnessy.screens import (
    ApprovalModal,
    ConfirmModal,
    HelpModal,
    SessionPickerScreen,
    SettingsScreen,
    handle_too_small_resize,
)
from hernnessy.sessions import (
    Session,
    SessionCorruptError,
    SessionSchemaError,
    SessionStore,
)
from hernnessy.subagents import SubagentDef, load_definitions
from hernnessy.tools import default_tools

SPINNER_FRAMES = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"


def _truncate_cells(text: str, max_cells: int) -> str:
    """Truncate by terminal cells (never by character count — §1.1)."""
    if cell_len(text) <= max_cells:
        return text
    if max_cells <= 0:
        return ""
    out: list[str] = []
    width = 0
    for ch in text:
        cw = cell_len(ch)
        if width + cw > max_cells - 1:
            break
        out.append(ch)
        width += cw
    return "".join(out) + "…"


CSS_TEXT = """
Screen { background: $surface; color: $text; }
#title-bar { height: 2; border-bottom: tall $border; padding: 0 1; }
#chat-banner { height: auto; padding: 0 1; color: $error; text-style: bold; }
#transcript { height: 1fr; min-height: 3; scrollbar-size-vertical: 1; }
.msg { padding: 0 1; margin-bottom: 1; }
.msg-label { color: $text; text-style: bold dim; }
.msg-assistant.-cursor .msg-label, .msg-tool.-cursor .msg-label { color: $accent; text-style: bold; }
.msg-error { color: $error; }
.msg-notice { color: $text; text-style: dim; }
.msg-tool { border-left: tall $border; }
.msg-tool.-cursor { border-left: tall $accent; }
.msg-tool RichLog { height: auto; max-height: 14; }
Collapsible.msg-tool > .title { text-style: bold; }
#jump-latest { height: 1; align-horizontal: right; margin: 0 1; }
#input { height: 5; max-height: 10; border: tall $border; }
#input:focus { border: tall $accent; }
#status-bar { height: 2; border-top: tall $border; padding: 0 1; }
#debug-drawer { height: 8; border-top: tall $border; }
#approval-dialog { width: 90%; max-width: 72; height: 85%; max-height: 20; border: tall $accent; padding: 0 1; background: $surface; }
#approval-title { height: 2; border-bottom: tall $border; text-style: bold; }
#approval-detail { height: 1fr; border: tall $border; padding: 0 1; }
#approval-buttons { height: 3; }
#approval-buttons Button { margin-right: 1; }
#btn-deny:focus { text-style: bold; }
#session-table { height: 1fr; }
#picker-filter, #picker-rename { height: 3; border: tall $border; margin: 0 1; }
#picker-filter:focus, #picker-rename:focus { border: tall $accent; }
#picker-detail { height: 2; padding: 0 1; text-style: dim; }
#picker-actions { height: 3; padding: 0 1; }
#picker-actions Button { margin-right: 1; }
#picker-empty { height: 1fr; align: center middle; text-align: center; }
#settings-tabs { height: 1fr; }
.field-label { width: 23; }
Input.-invalid, Select.-invalid { border: tall $error; }
#settings-status { height: 1; padding: 0 1; text-style: bold; }
#effective-config { height: 8; border: tall $border; }
#help-dialog, #confirm-dialog { border: tall $accent; padding: 0 1; background: $surface; }
#help-dialog { width: 90%; max-width: 64; height: 85%; max-height: 18; }
#confirm-dialog { width: 90%; max-width: 56; height: auto; }
#confirm-accept.-danger { color: $error; text-style: bold; }
#too-small { display: none; width: 100%; text-align: center; padding-top: 10; }
"""


class ChatInput(TextArea):
    """Prompt editor: Enter sends, ctrl+enter newlines, Esc ladder, history."""

    class SendRequested(Message):
        pass

    class EscapePressed(Message):
        pass

    class HistoryNav(Message):
        def __init__(self, direction: str) -> None:
            super().__init__()
            self.direction = direction

    class PageScroll(Message):
        def __init__(self, direction: str) -> None:
            super().__init__()
            self.direction = direction

    class ToggleDebugRequested(Message):
        pass

    history_browsing: bool = False
    expected_recall: str | None = None

    async def _on_key(self, event: events.Key) -> None:
        key = event.key
        if key == "enter":
            event.prevent_default()
            self.post_message(self.SendRequested())
            return
        if key == "ctrl+enter":
            event.prevent_default()
            self.insert("\n")
            return
        if key == "ctrl+d":
            event.prevent_default()
            self.post_message(self.ToggleDebugRequested())
            return
        if key == "escape":
            event.prevent_default()
            self.post_message(self.EscapePressed())
            return
        if key in ("pageup", "pagedown"):
            event.prevent_default()
            self.post_message(self.PageScroll(key))
            return
        if key in ("up", "down") and (not self.text.strip() or self.history_browsing):
            event.prevent_default()
            self.post_message(self.HistoryNav(key))
            return
        await super()._on_key(event)


class ChatScreen(Screen):
    BINDINGS: ClassVar = [
        Binding("ctrl+s", "open_picker", "sessions", show=False),
        Binding("ctrl+d", "toggle_debug", "debug", show=False),
    ]

    def __init__(self) -> None:
        super().__init__()
        self._turn_running = False
        self._phase = "idle"  # stream | tool | approval | idle
        self._worker: Any = None
        self._activity = "idle"
        self._detail = ""
        self._spinner_idx = 0
        self._history: list[str] = []
        self._hist_index: int | None = None
        self._assistant_box: Vertical | None = None
        self._assistant_label: Static | None = None
        self._md: Markdown | None = None
        self._md_stream: MarkdownStream | None = None
        self._md_parts: list[str] = []
        self._md_fallback = False
        self._md_last_flush = 0.0
        self._tool_blocks: dict[str, Collapsible] = {}
        self._tool_meta: dict[str, tuple[str, str]] = {}
        self._tool_logs: dict[str, RichLog] = {}
        self._tool_streamed: set[str] = set()
        self._cursor_idx: int | None = None
        self._banner_blocking = False
        self._debug_open = False

    # -- composition --------------------------------------------------------

    def compose(self) -> ComposeResult:
        yield Static("", id="title-bar")
        banner = Static("", id="chat-banner")
        banner.styles.display = "none"
        yield banner
        yield VerticalScroll(id="transcript", can_focus=True)
        drawer = VerticalScroll(id="debug-drawer")
        drawer.styles.display = "none"
        yield drawer
        jump = Button("↓ jump to latest", id="jump-latest")
        jump.styles.display = "none"
        yield jump
        yield ChatInput(show_line_numbers=False, id="input")
        yield Static("", id="status-bar")
        yield Footer()
        too_small = Static("", id="too-small")
        yield too_small

    def on_mount(self) -> None:
        app = self._app()
        self.set_interval(0.12, self._tick_spinner)
        debug_log = RichLog(id="debug-log", max_lines=1000)
        if hasattr(debug_log, "wrap"):
            debug_log.wrap = True  # type: ignore[attr-defined]
        self.query_one("#debug-drawer", VerticalScroll).mount(debug_log)
        for line in app._debug_buffer:
            self.append_debug(line)
        session = app.session
        if session is not None:
            self.render_session(session)
        self.refresh_banner()
        self.refresh_title()
        self._render_status()
        self.query_one("#input", ChatInput).focus()
        if app.loaded.settings.debug_default:
            self.set_debug_open(True)

    def _app(self) -> HernnessyApp:
        return cast("HernnessyApp", self.app)

    def on_resize(self, event: events.Resize) -> None:
        handle_too_small_resize(self, event)

    # -- banner / title / status ---------------------------------------------

    def refresh_banner(self) -> None:
        app = self._app()
        settings = app.loaded.settings
        banner = self.query_one("#chat-banner", Static)
        profile = settings.active()
        text: str | None = None
        if profile is None:
            text = (
                "! No provider profile configured. Open Settings "
                "(ctrl+p → Settings) to create one. Sending is disabled."
            )
        elif not profile.api_key_env or not os.environ.get(profile.api_key_env):
            text = (
                f"! Missing API key — environment variable {profile.api_key_env or '(unset)'} "
                "is not set. Export it and restart Hernnessy, or set api_key_env "
                "in Settings (ctrl+p → Settings). Sending is disabled."
            )
        self._banner_blocking = text is not None
        if text is None:
            banner.styles.display = "none"
            banner.update(Text(""))
        else:
            banner.update(Text(text))
            banner.styles.display = "block"

    def refresh_title(self) -> None:
        app = self._app()
        session = app.session
        title = session.title if session else "New session"
        left = f"Hernnessy — {title}"
        workspace = app.loaded.settings.resolved_workspace(Path.cwd())
        right = workspace.name or str(workspace)
        usable = 78  # padding 0 1 on an 80-cell row
        left = _truncate_cells(left, usable - cell_len(right) - 1)
        gap = max(usable - cell_len(left) - cell_len(right), 1)
        self.query_one("#title-bar", Static).update(Text(left + " " * gap + right))

    def set_status(self, activity: str, detail: str = "") -> None:
        self._activity = activity
        self._detail = detail
        self._render_status()

    def set_status_detail(self, detail: str) -> None:
        self._detail = detail
        self._render_status()

    def _render_status(self) -> None:
        app = self._app()
        profile = app.loaded.settings.active()
        model_text = f"{profile.name}/{profile.model}" if profile else "no profile"
        if self._activity == "idle":
            prefix = ""
        elif app.reduce_motion:
            prefix = "… "
        else:
            frames = SPINNER_FRAMES
            prefix = frames[self._spinner_idx % len(frames)] + " "
        left = prefix + self._activity
        if self._detail:
            left += f" · {self._detail}"
        usable = 78
        left = _truncate_cells(left, usable - cell_len(model_text) - 1)
        gap = max(usable - cell_len(left) - cell_len(model_text), 1)
        try:
            self.query_one("#status-bar", Static).update(
                Text(left + " " * gap + model_text)
            )
        except NoMatches:
            return

    def _tick_spinner(self) -> None:
        if self._activity != "idle" and not self._app().reduce_motion:
            self._spinner_idx += 1
            self._render_status()

    # -- transcript helpers -----------------------------------------------------

    def _transcript(self) -> VerticalScroll:
        return self.query_one("#transcript", VerticalScroll)

    def _scroll_follow(self) -> None:
        t = self._transcript()
        if t.is_vertical_scroll_end:
            t.scroll_end(animate=False)
        self._sync_jump_button()

    def _sync_jump_button(self) -> None:
        try:
            btn = self.query_one("#jump-latest", Button)
        except NoMatches:
            return
        show = self._turn_running and not self._transcript().is_vertical_scroll_end
        btn.styles.display = "block" if show else "none"

    def jump_visible(self) -> bool:
        return self.query_one("#jump-latest", Button).styles.display != "none"

    def jump_to_latest(self) -> None:
        self._transcript().scroll_end(animate=False)
        self.query_one("#input", ChatInput).focus()
        self._sync_jump_button()

    def add_notice(self, text: str, *, attention: bool = False) -> None:
        prefix = "" if (attention or text.startswith("!")) else "· "
        self._transcript().mount(Static(Text(prefix + text), classes="msg msg-notice"))
        self._scroll_follow()

    def _append_user(self, text: str) -> None:
        self._transcript().mount(Static(Text(f"you> {text}"), classes="msg msg-user"))
        self._scroll_follow()

    def _append_error(self, text: str) -> None:
        try:
            self._transcript().mount(Static(Text(text), classes="msg msg-error"))
        except NoMatches:
            return
        self._scroll_follow()

    async def _ensure_assistant(self) -> None:
        if self._assistant_box is not None:
            return
        box = Vertical(classes="msg msg-assistant")
        label = Static("assistant", classes="msg-label")
        md = Markdown("", classes="msg-body")
        box.styles.height = "auto"
        md.styles.height = "auto"
        await self._transcript().mount(box)
        await box.mount(label)
        await box.mount(md)
        self._assistant_box = box
        self._assistant_label = label
        self._md = md
        self._md_parts = []
        self._md_fallback = False
        try:
            self._md_stream = Markdown.get_stream(md)
        except Exception as e:  # noqa: BLE001 - any stream failure falls back to batched updates
            self._app().debug_log(f"markdown stream unavailable: {e}")
            self._md_stream = None
            self._md_fallback = True

    async def _md_write(self, text: str) -> None:
        self._md_parts.append(text)
        if self._md_stream is not None and not self._md_fallback:
            try:
                result = self._md_stream.write(text)
                if inspect.isawaitable(result):
                    await result
                if self._md is not None:
                    self._md.refresh(layout=True)
                return
            except Exception:  # noqa: BLE001 - any stream failure falls back to batched updates
                self._md_fallback = True
        if self._md is not None:
            now = time.monotonic()
            if now - self._md_last_flush >= 0.1:
                self._md_last_flush = now
                try:
                    await self._md.update("".join(self._md_parts))
                    if self._md is not None:
                        self._md.refresh(layout=True)
                except Exception as e:  # noqa: BLE001 - rendering fallback is best-effort
                    self._app().debug_log(f"markdown update failed: {e}")

    async def _close_md_stream(self) -> None:
        if self._md_stream is not None:
            try:
                await self._md_stream.stop()
            except Exception as e:  # noqa: BLE001 - stream teardown is best-effort
                self._app().debug_log(f"markdown stream close failed: {e}")
            self._md_stream = None

    def _open_assistant_box(self) -> None:
        self._assistant_box = None
        self._assistant_label = None
        self._md = None
        self._md_parts = []
        self._tool_blocks = {}
        self._tool_meta = {}
        self._tool_logs = {}
        self._tool_streamed = set()

    # -- session rendering (restore/switch) -------------------------------------

    def render_session(self, session: Session) -> None:
        transcript = self._transcript()
        transcript.remove_children()
        self._open_assistant_box()
        self._cursor_idx = None
        calls_by_id: dict[str, dict] = {}
        for m in session.messages:
            for call in m.get("tool_calls") or []:
                calls_by_id[str(call.get("id", ""))] = call
        if not session.messages:
            profile = self._app().loaded.settings.active()
            label = f"{profile.name}/{profile.model}" if profile else "no profile"
            self.add_notice(
                f"New session · {label}\n"
                "Type below. Enter sends, Ctrl+Enter inserts a newline. "
                "ctrl+p commands · ctrl+s sessions · ctrl+d debug · ? help"
            )
        for m in session.messages:
            role = m.get("role")
            if role == "user":
                transcript.mount(
                    Static(Text(f"you> {m.get('content', '')}"), classes="msg msg-user")
                )
            elif role == "assistant":
                status_note = m.get("status")
                header = "assistant" + (f" ({status_note})" if status_note else "")
                box = Vertical(classes="msg msg-assistant")
                box.styles.height = "auto"
                transcript.mount(box)
                box.mount(Static(header, classes="msg-label"))
                try:
                    md = Markdown(str(m.get("content", "")), classes="msg-body")
                    md.styles.height = "auto"
                    box.mount(md)
                except Exception:  # noqa: BLE001 - malformed Markdown falls back to plain text
                    box.mount(
                        Static(Text(str(m.get("content", ""))), classes="msg-body")
                    )
            elif role == "tool":
                call = calls_by_id.get(str(m.get("tool_call_id", "")), {})
                name = str(m.get("name") or call.get("name", "tool"))
                summary = self._stored_summary(name, call)
                status = str(m.get("status") or "done")
                collapsible = Collapsible(
                    title=f"▸ {name} · {summary} · {status}",
                    collapsed=True,
                    classes="msg-tool",
                )
                transcript.mount(collapsible)
                log = RichLog(max_lines=2000)
                collapsible.mount(log)
                log.write(Text(str(m.get("content", ""))))
        if session.migrated_from is not None:
            self.add_notice(
                f"Session migrated from schema v{session.migrated_from} "
                "(original backed up)."
            )
            session.migrated_from = None
        self.refresh_title()

    @staticmethod
    def _stored_summary(name: str, call: dict) -> str:
        args_text = str(call.get("arguments", "") or "{}")
        try:
            import json as _json

            args = _json.loads(args_text)
            if not isinstance(args, dict):
                args = {}
        except _json.JSONDecodeError, TypeError, ValueError:
            args = {}
        if name == "shell":
            text = str(args.get("command", ""))
        elif name in ("read_file", "write_file", "edit_file", "list_dir"):
            text = str(args.get("path", "."))
        elif name == "glob":
            text = str(args.get("pattern", ""))
        elif name == "grep":
            text = f"{args.get('pattern', '')} in {args.get('path', '.')}"
        elif name == "delegate":
            text = str(args.get("agent", ""))
        else:
            text = name
        text = " ".join(text.split())
        return text[:59] + "…" if len(text) > 60 else text

    # -- turn execution ----------------------------------------------------------

    @on(ChatInput.SendRequested)
    def _send_requested(self) -> None:
        inp = self.query_one("#input", ChatInput)
        text = inp.text
        if self._turn_running:
            self.set_status_detail("turn in progress — esc cancels")
            return
        if self._banner_blocking:
            self.set_status_detail("sending disabled — see banner above")
            return
        if not text.strip():
            return
        if not self._history or self._history[-1] != text:
            self._history.append(text)
        self._hist_index = None
        inp.history_browsing = False
        inp.expected_recall = None
        self._append_user(text)
        inp.clear()
        self._turn_running = True
        self._phase = "stream"
        self.set_status("streaming")
        self._worker = self._turn_worker(text)

    async def _approve(self, request: ApprovalRequest) -> str:
        result = await self.app.push_screen_wait(
            ApprovalModal(request.meta, request.detail)
        )
        return str(result)

    async def _on_event(self, event: Any) -> None:
        if isinstance(event, StatusChanged):
            phase_map = {
                "streaming": "stream",
                "calling": "stream",
                "retrying": "stream",
                "running tool": "tool",
                "waiting approval": "approval",
            }
            self._phase = phase_map.get(event.activity, self._phase)
            if event.activity.startswith("calling "):
                self._phase = "stream"
            if event.activity == "streaming" and self._assistant_box is not None:
                # New model request in this turn: start a fresh assistant
                # block so iteration order matches the transcript (AC-3).
                await self._close_md_stream()
                self._open_assistant_box()
            self.set_status(event.activity, event.detail)
        elif isinstance(event, StreamTextDelta):
            await self._ensure_assistant()
            await self._md_write(event.text)
            self._scroll_follow()
        elif isinstance(event, ToolBlockStarted):
            await self._ensure_assistant()
            collapsible = Collapsible(
                title=f"▸ {event.name} · {event.summary} · running…",
                collapsed=True,
                classes="msg-tool",
            )
            if hasattr(collapsible, "can_focus"):
                collapsible.can_focus = False  # type: ignore[attr-defined]
            await self._transcript().mount(collapsible)
            log = RichLog(max_lines=2000)
            await collapsible.mount(log)
            self._tool_blocks[event.call_id] = collapsible
            self._tool_meta[event.call_id] = (event.name, event.summary)
            self._tool_logs[event.call_id] = log
            self._scroll_follow()
        elif isinstance(event, ToolOutputDelta):
            log = self._tool_logs.get(event.call_id)
            if log is not None:
                log.write(Text(event.text))
                self._tool_streamed.add(event.call_id)
            self._scroll_follow()
        elif isinstance(event, ToolBlockFinished):
            collapsible = self._tool_blocks.get(event.call_id)
            meta = self._tool_meta.get(event.call_id, ("tool", ""))
            if collapsible is not None:
                collapsible.title = f"▸ {meta[0]} · {meta[1]} · {event.status}"
                log = self._tool_logs.get(event.call_id)
                if (
                    log is not None
                    and event.call_id not in self._tool_streamed
                    and event.output
                ):
                    log.write(Text(event.output))
        elif isinstance(event, Notice):
            self.add_notice(event.text)
        elif isinstance(event, ErrorBlock):
            self._append_error(event.text)
        elif isinstance(event, TurnFinished):
            await self._close_md_stream()
            if self._assistant_label is not None:
                suffix = {
                    "aborted": " (aborted)",
                    "error": " (error)",
                }.get(event.outcome, "")
                self._assistant_label.update(Text("assistant" + suffix))
            self._open_assistant_box()
            self._turn_running = False
            self._phase = "idle"
            self.set_status("idle")
            self.refresh_title()
            self._sync_jump_button()

    @work(exclusive=True, name="turn")
    async def _turn_worker(self, user_text: str) -> None:
        app = self._app()
        try:
            if app.session is None:
                return
            await app.runner.run_turn(
                app.session, user_text, emit=self._on_event, approve=self._approve
            )
        except Exception as e:  # noqa: BLE001 - surface unexpected failures instead of dying
            self._append_error(f"! ERROR internal: {e}")
        finally:
            await self._close_md_stream()
            self._open_assistant_box()
            self._turn_running = False
            self._phase = "idle"
            self.set_status("idle")
            self._sync_jump_button()

    # -- cancellation -------------------------------------------------------------

    def request_cancel(self) -> None:
        if not self._turn_running:
            return
        if self._phase == "approval":
            return  # the modal owns Esc (deny)
        if self._phase == "tool":
            modal = ConfirmModal(
                "Terminate running tool?",
                "The tool will be terminated and marked interrupted.",
                cancel_label="Keep running",
                accept_label="Terminate tool",
                danger=True,
            )

            def _done(ok: bool | None) -> None:
                if ok and self._worker is not None:
                    self._worker.cancel()

            self.app.push_screen(modal, callback=_done)
            return
        if self._worker is not None:
            self._worker.cancel()

    # -- input-linked handlers ------------------------------------------------------

    @on(ChatInput.ToggleDebugRequested)
    def _toggle_debug_requested(self) -> None:
        self.action_toggle_debug()

    @on(ChatInput.EscapePressed)
    def _escape_in_input(self) -> None:
        if self._turn_running:
            self.request_cancel()
        else:
            self._transcript().focus()

    @on(ChatInput.PageScroll)
    def _page_scroll(self, event: ChatInput.PageScroll) -> None:
        t = self._transcript()
        if event.direction == "pageup":
            t.scroll_page_up()
        else:
            t.scroll_page_down()
        self._sync_jump_button()

    @on(ChatInput.HistoryNav)
    def _history_nav(self, event: ChatInput.HistoryNav) -> None:
        if not self._history:
            return
        if event.direction == "up":
            if self._hist_index is None:
                self._hist_index = len(self._history) - 1
            else:
                self._hist_index = max(self._hist_index - 1, 0)
            self._set_recall(self._history[self._hist_index])
        else:
            if self._hist_index is None:
                return
            self._hist_index += 1
            if self._hist_index >= len(self._history):
                self._hist_index = None
                self._set_recall("")
            else:
                self._set_recall(self._history[self._hist_index])

    def _set_recall(self, text: str) -> None:
        inp = self.query_one("#input", ChatInput)
        inp.expected_recall = text
        inp.history_browsing = True
        inp.text = text

    @on(TextArea.Changed, "#input")
    def _input_changed(self) -> None:
        inp = self.query_one("#input", ChatInput)
        if inp.history_browsing and inp.text != inp.expected_recall:
            inp.history_browsing = False
            inp.expected_recall = None
            self._hist_index = None
        # Grow the input up to 10 rows (§3.4).
        width = max(inp.size.width - 2, 10)
        visual = 0
        for line in inp.text.splitlines() or [""]:
            visual += max(1, -(-cell_len(line) // width))
        inp.styles.height = min(5 + max(visual - 3, 0), 10)

    @on(Button.Pressed, "#jump-latest")
    def _jump_pressed(self) -> None:
        self.jump_to_latest()

    # -- actions / keys -------------------------------------------------------------

    def action_open_picker(self) -> None:
        self._app().open_picker()

    def action_toggle_debug(self) -> None:
        self.set_debug_open(not self._debug_open)

    def set_debug_open(self, open_: bool) -> None:
        self._debug_open = open_
        drawer = self.query_one("#debug-drawer", VerticalScroll)
        drawer.styles.display = "block" if open_ else "none"

    def append_debug(self, line: str) -> None:
        try:
            log = self.query_one("#debug-log", RichLog)
        except NoMatches:
            return
        log.write(Text(line))

    def _blocks(self) -> list[Any]:
        return [
            w
            for w in self._transcript().children
            if w.has_class("msg") or w.has_class("msg-tool")
        ]

    def _set_cursor(self, idx: int) -> None:
        blocks = self._blocks()
        if not blocks:
            return
        idx = max(0, min(idx, len(blocks) - 1))
        self._cursor_idx = idx
        for i, block in enumerate(blocks):
            if i == idx:
                block.add_class("-cursor")
            else:
                block.remove_class("-cursor")
        blocks[idx].scroll_visible(animate=False)

    def on_key(self, event: events.Key) -> None:
        focused = self.focused
        if isinstance(focused, (TextArea,)):
            return  # ChatInput handles its own keys (incl. Esc ladder row)
        key = event.key
        if key == "escape":
            event.prevent_default()
            drawer = self.query_one("#debug-drawer", VerticalScroll)
            if focused is drawer and self._debug_open:
                self.set_debug_open(False)
            self.query_one("#input", ChatInput).focus()
            return
        if key == "q":
            event.prevent_default()
            self._app().quit_flow()
            return
        if key in ("?", "question_mark"):
            event.prevent_default()
            self.app.push_screen(HelpModal())
            return
        if focused is not self._transcript():
            return
        blocks = self._blocks()
        if key in (
            "up",
            "k",
            "down",
            "j",
            "home",
            "end",
            "enter",
            "space",
            "pageup",
            "pagedown",
        ):
            event.prevent_default()
        if key in ("up", "k"):
            self._set_cursor((self._cursor_idx or 0) - 1)
        elif key in ("down", "j"):
            self._set_cursor((self._cursor_idx or 0) + 1)
        elif key == "home":
            self._set_cursor(0)
        elif key == "end":
            self._set_cursor(len(blocks) - 1)
            self.jump_to_latest()
        elif key in ("enter", "space"):
            if self._cursor_idx is not None and 0 <= self._cursor_idx < len(blocks):
                target = blocks[self._cursor_idx]
                if isinstance(target, Collapsible):
                    target.collapsed = not target.collapsed
        elif key == "pageup":
            self._transcript().scroll_page_up()
            self._sync_jump_button()
        elif key == "pagedown":
            self._transcript().scroll_page_down()
            self._sync_jump_button()


# -- command palette provider (§5) -------------------------------------------------


def _provider_factory() -> type[Provider]:
    return HernnessyCommands


class HernnessyCommands(Provider):
    """Palette hits from the binding §5.3 inventory."""

    def _app(self) -> HernnessyApp:
        return cast("HernnessyApp", self.app)

    async def discover(self) -> Hits:
        for title, help_text, callback in self._app().palette_items():
            yield Hit(1.0, title, callback, help=help_text)

    async def search(self, query: str) -> Hits:
        matcher = self.matcher(query)
        scored: list[tuple[float, Hit]] = []
        for title, help_text, callback in self._app().palette_items(search_all=True):
            score = matcher.match(title) or 0.0
            if score > 0:
                scored.append((score, Hit(score, title, callback, help=help_text)))
        for score, hit in sorted(scored, key=lambda p: -p[0]):
            yield hit


# -- application ---------------------------------------------------------------------


class HernnessyApp(App[None]):
    COMMANDS: ClassVar = {_provider_factory}
    BINDINGS: ClassVar = [
        # Override Textual defaults: ctrl+q must route through the
        # quit-while-running confirm; ctrl+c is unbound by design (OQ4).
        Binding("ctrl+q", "quit_flow", "Quit", show=False, priority=True),
        Binding("ctrl+c", "noop", "", show=False),
    ]
    CSS = CSS_TEXT

    def __init__(
        self,
        loaded: LoadedSettings,
        store: SessionStore,
        definitions: dict[str, SubagentDef],
        definition_errors: list[str],
    ) -> None:
        super().__init__()
        self.loaded = loaded
        self.store = store
        self.definitions = definitions
        self.definition_errors = definition_errors
        self.runner: Runner  # set by main() before run()
        self.session: Session | None = None
        self.reduce_motion = loaded.settings.reduce_motion
        self._debug_buffer: deque[str] = deque(maxlen=500)
        self._chat: ChatScreen | None = None
        if "hernnessy-high-contrast" not in self.available_themes:
            self.register_theme(
                Theme(
                    name="hernnessy-high-contrast",
                    primary="#ffd700",
                    secondary="#ffffff",
                    warning="#ffd700",
                    error="#ff5555",
                    success="#55ff55",
                    accent="#00ffff",
                    foreground="#ffffff",
                    background="#000000",
                    surface="#000000",
                    panel="#000000",
                    dark=True,
                )
            )
        self.theme = (
            loaded.settings.theme
            if loaded.settings.theme in self.available_themes
            else "textual-dark"
        )

    # -- lifecycle -----------------------------------------------------------------

    def on_mount(self) -> None:
        self.session = self.store.most_recent()
        if self.session is None:
            profile = self.loaded.settings.active()
            workspace = self.loaded.settings.resolved_workspace(Path.cwd())
            self.session = self.store.new_session(
                profile.name if profile else "",
                profile.model if profile else "",
                str(workspace),
            )
        if self.session.migrated_from is not None:
            self.store.save(self.session)
        self._chat = ChatScreen()
        self.push_screen(self._chat)
        if self.definition_errors and self._chat is not None:
            self._chat.add_notice(
                f"! {len(self.definition_errors)} agent definition(s) skipped "
                "— see Settings → Subagents."
            )

    @property
    def chat(self) -> ChatScreen:
        assert self._chat is not None
        return self._chat

    def turn_active(self) -> bool:
        return self._chat is not None and self._chat._turn_running

    def theme_names(self) -> list[str]:
        return sorted(self.available_themes)

    # -- actions bound from App bindings -------------------------------------------

    def action_command_palette(self) -> None:
        if isinstance(self.screen, ApprovalModal):
            return
        super().action_command_palette()

    def action_noop(self) -> None:
        return None

    def action_quit_flow(self) -> None:
        self.quit_flow()

    # -- session operations ----------------------------------------------------------

    def _blocked(self) -> bool:
        if self.turn_active():
            self.chat.set_status_detail("cancel the turn first (esc)")
            return True
        return False

    def new_session(self) -> None:
        if self._blocked():
            return
        profile = self.loaded.settings.active()
        workspace = self.loaded.settings.resolved_workspace(Path.cwd())
        self.session = self.store.new_session(
            profile.name if profile else "",
            profile.model if profile else "",
            str(workspace),
        )
        self.chat.render_session(self.session)

    def reset_to_new_session(self) -> None:
        profile = self.loaded.settings.active()
        workspace = self.loaded.settings.resolved_workspace(Path.cwd())
        self.session = self.store.new_session(
            profile.name if profile else "",
            profile.model if profile else "",
            str(workspace),
        )
        self.chat.render_session(self.session)

    def load_session(self, session_id: str) -> bool:
        try:
            session = self.store.load(session_id)
        except SessionSchemaError as e:
            self.chat.add_notice(
                f"! ERROR cannot open: schema v{e.version} is newer than "
                f"supported v{e.supported}. The file was not modified.",
                attention=True,
            )
            return False
        except SessionCorruptError:
            self.chat.add_notice(
                "! ERROR cannot open: session file is corrupt. "
                "The file was not modified.",
                attention=True,
            )
            return False
        self.session = session
        if session.migrated_from is not None:
            self.store.save(session)
        self.chat.render_session(session)
        return True

    def switch_session(self, session_id: str) -> bool:
        if self._blocked():
            return False
        return self.load_session(session_id)

    def refresh_title(self) -> None:
        if self._chat is not None:
            self.chat.refresh_title()

    # -- palette / screen operations --------------------------------------------------

    def open_picker(self) -> None:
        if self._blocked():
            return
        self.push_screen(SessionPickerScreen())

    def open_settings(self) -> None:
        self.push_screen(SettingsScreen())

    def set_active_profile(self, name: str) -> None:
        if name not in self.loaded.settings.providers:
            return
        self.loaded.settings.active_profile = name
        profile = self.loaded.settings.providers[name]
        if self.session is not None:
            self.session.profile = name
            self.session.model = profile.model
            if self.session.messages:
                self.store.save(self.session)
        self.chat.refresh_title()
        self.chat.refresh_banner()
        self.chat._render_status()

    def apply_settings_side_effects(self) -> None:
        settings = self.loaded.settings
        self.reduce_motion = settings.reduce_motion
        if settings.theme in self.available_themes:
            self.theme = settings.theme
        self.chat.refresh_banner()
        self.chat._render_status()
        self.chat.set_debug_open(settings.debug_default)

    def export_session(self, fmt: str) -> None:
        if self.session is None or not self.session.messages:
            self.chat.add_notice("no session to export")
            return
        secrets: list[str] | None = None
        if self.loaded.settings.redact_exports:
            secrets = [
                value
                for p in self.loaded.settings.providers.values()
                if p.api_key_env and (value := os.environ.get(p.api_key_env))
            ]
        path = self.store.export(self.session, fmt, redact_secrets=secrets)
        label = "Markdown" if fmt == "md" else "JSONL"
        self.chat.add_notice(f"Exported {label} to {path}.")

    def cmd_reload_definitions(self) -> None:
        defs, errors = self.runner.reload_definitions()
        self.definitions = defs
        self.definition_errors = errors
        if errors:
            self.chat.add_notice(
                f"! {len(errors)} agent definition(s) skipped "
                "— see Settings → Subagents.",
                attention=True,
            )
        else:
            self.chat.add_notice(f"Agent definitions reloaded ({len(defs)} loaded).")

    def quit_flow(self) -> None:
        if self.turn_active():
            modal = ConfirmModal(
                "Quit while a turn is running?",
                "The turn will be cancelled and the session saved as-is.",
                cancel_label="Stay",
                accept_label="Quit anyway",
                danger=True,
            )

            def _done(ok: bool | None) -> None:
                if ok:
                    if self._chat is not None and self._chat._worker is not None:
                        self._chat._worker.cancel()
                    self.exit()

            self.push_screen(modal, callback=_done)
        else:
            self.exit()

    def palette_items(
        self, *, search_all: bool = False
    ) -> list[tuple[str, str, Callable[[], Any]]]:
        blocked_help = "cancel the turn first (esc)"
        turn = self.turn_active()
        items: list[tuple[str, str, Callable[[], Any]]] = [
            (
                "New session",
                blocked_help if turn else "start a fresh session",
                self.new_session,
            ),
            (
                "Switch session…",
                blocked_help if turn else "open the session picker (ctrl+s)",
                self.open_picker,
            ),
        ]
        entries = self.store.list_entries()
        shown = entries if search_all else entries[:5]
        for entry in shown:
            if not search_all and turn:
                help_text = blocked_help
            else:
                help_text = (
                    f"{entry.profile}/{entry.model} · {entry.message_count} msgs"
                )
            items.append(
                (
                    f"Switch to session: {entry.title}",
                    help_text,
                    (lambda sid=entry.id: self.switch_session(sid)),
                )
            )
        for name, profile in self.loaded.settings.providers.items():
            items.append(
                (
                    f"Switch model: {name} · {profile.model}",
                    "activate this provider profile",
                    (lambda n=name: self.set_active_profile(n)),
                )
            )
        items += [
            ("Settings", "provider, tools, permissions, general", self.open_settings),
            (
                "Toggle debug drawer",
                "ctrl+d",
                lambda: self.chat.action_toggle_debug(),
            ),
            (
                "Export session (Markdown)",
                "write a Markdown export",
                lambda: self.export_session("md"),
            ),
            (
                "Export session (JSONL)",
                "write a JSONL export",
                lambda: self.export_session("jsonl"),
            ),
            (
                "Reload agent definitions",
                "re-read .hernnessy/agents/",
                self.cmd_reload_definitions,
            ),
            (
                "Help / keybindings",
                "?",
                lambda: self.push_screen(HelpModal()),
            ),
        ]
        if turn:
            items.append(
                (
                    "Cancel turn",
                    "esc",
                    lambda: self.chat.request_cancel(),
                )
            )
        if self._chat is not None and self._chat.jump_visible():
            items.append(
                (
                    "Jump to latest",
                    "scroll to bottom",
                    lambda: self.chat.jump_to_latest(),
                )
            )
        items.append(("Quit", "exit Hernnessy", self.quit_flow))
        return items

    # -- debug log ---------------------------------------------------------------------

    def debug_log(self, line: str) -> None:
        """Redact secrets upstream, then stamp and forward to the drawer."""
        secrets = [
            os.environ.get(p.api_key_env, "")
            for p in self.loaded.settings.providers.values()
            if p.api_key_env
        ]
        redacted = redact(line, *secrets)
        redacted = re.sub(r"Bearer\s+\S+", "Bearer •••", redacted)
        stamped = f"{datetime.now().strftime('%H:%M:%S')} {redacted}"
        self._debug_buffer.append(stamped)
        if self._chat is not None:
            self.chat.append_debug(stamped)


def main() -> None:
    cwd = Path.cwd()
    try:
        loaded = load_settings(cwd)
    except ConfigError as e:
        print(
            f"Hernnessy: invalid config in {e.path}: {e.key}: "
            f"expected {e.expected} (got {e.got!r}). Fix it and restart.",
            file=sys.stderr,
        )
        raise SystemExit(2) from e
    store = SessionStore(loaded.settings.resolved_data_dir())
    definitions, definition_errors = load_definitions(loaded.agents_dir)
    app = HernnessyApp(loaded, store, definitions, definition_errors)
    runner = Runner(
        loaded,
        store,
        tools=default_tools(),
        definitions=definitions,
        debug=app.debug_log,
    )
    app.runner = runner
    app.run()
