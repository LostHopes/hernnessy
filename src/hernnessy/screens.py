"""Textual screens/modals for Hernnessy (docs/tui/agent-harness.md §§4-8).

Chat screen and the app itself live in ``app.py``; this module holds the
approval modal, shared confirm modal, help overlay, session picker, and
settings screen.
"""

from __future__ import annotations

import dataclasses
import os
import weakref
from datetime import UTC, datetime
from typing import TYPE_CHECKING, ClassVar, cast

from rich.text import Text
from textual import events, on
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.css.query import NoMatches
from textual.screen import ModalScreen, Screen
from textual.widget import Widget
from textual.widgets import (
    Button,
    DataTable,
    Footer,
    Input,
    Label,
    Select,
    Static,
    Switch,
    TabbedContent,
    TabPane,
)

from hernnessy.config import (
    ProviderProfile,
    Settings,
    load_settings,
    save_project_settings,
    save_remembered,
)
from hernnessy.permissions import Rule
from hernnessy.sessions import SessionCorruptError, SessionEntry, SessionSchemaError

if TYPE_CHECKING:
    from hernnessy.app import HernnessyApp

ALL_TOOLS = (
    "read_file",
    "write_file",
    "edit_file",
    "shell",
    "list_dir",
    "glob",
    "grep",
)


def _app(screen: Screen) -> HernnessyApp:
    return cast("HernnessyApp", screen.app)


_DISPLAY_SAVED: weakref.WeakKeyDictionary[Screen, dict[Widget, str]] = (
    weakref.WeakKeyDictionary()
)


def handle_too_small_resize(screen: Screen, event: events.Resize) -> None:
    """Below 80x24 show only the too-small message (E1/NFR-9)."""
    too_small = event.size.width < 80 or event.size.height < 24
    screen.set_class(too_small, "-too-small")
    if too_small:
        if screen not in _DISPLAY_SAVED:
            _DISPLAY_SAVED[screen] = {
                child: child.styles.display for child in screen.children
            }
        for child in screen.children:
            child.styles.display = "block" if child.id == "too-small" else "none"
    else:
        saved = _DISPLAY_SAVED.pop(screen, None)
        if saved:
            for child, disp in saved.items():
                child.styles.display = disp or "block"
        for child in screen.children:
            if child.id == "too-small":
                child.styles.display = "none"
    if too_small:
        try:
            widget = screen.query_one("#too-small", Static)
        except NoMatches:
            return
        widget.update(
            Text(
                "Terminal too small\n"
                f"Hernnessy needs at least 80×24. Current size: "
                f"{event.size.width}×{event.size.height}. "
                "Resize the terminal to continue."
            )
        )


# -- approval modal (§4) ------------------------------------------------------


class ApprovalModal(ModalScreen[str]):
    """Blocking approval (FR-16/FR-30): once | always | deny. Esc = deny."""

    BINDINGS: ClassVar = [Binding("ctrl+p", "noop", "", show=False, priority=True)]

    def action_noop(self) -> None:
        return None

    def __init__(self, meta: str, detail: str) -> None:
        super().__init__()
        self._meta = meta
        self._detail = detail

    def compose(self) -> ComposeResult:
        with Vertical(id="approval-dialog"):
            yield Static("Approval required", id="approval-title")
            yield Static(self._meta, id="approval-meta")
            with VerticalScroll(id="approval-detail"):
                yield Static(Text(self._detail), id="approval-detail-text")
            yield Static(
                "PgUp/PgDn scroll · ←/→ choose · Enter confirm · Esc = deny",
                id="approval-hint",
            )
            with Horizontal(id="approval-buttons"):
                yield Button("Approve once", id="btn-approve-once")
                yield Button("Always allow (project)", id="btn-always-allow")
                yield Button("Deny (Esc)", id="btn-deny")

    def on_mount(self) -> None:
        self.query_one("#btn-deny", Button).focus()

    @on(Button.Pressed)
    def _pressed(self, event: Button.Pressed) -> None:
        result = {
            "btn-approve-once": "once",
            "btn-always-allow": "always",
            "btn-deny": "deny",
        }[event.button.id or ""]
        self.dismiss(result)

    def on_key(self, event: events.Key) -> None:
        if event.key == "escape":
            event.prevent_default()
            self.dismiss("deny")
            return
        if event.key in ("pageup", "pagedown"):
            event.prevent_default()
            detail = self.query_one("#approval-detail", VerticalScroll)
            if event.key == "pageup":
                detail.scroll_page_up()
            else:
                detail.scroll_page_down()
            return
        if event.key in ("left", "right"):
            focused = self.focused
            if isinstance(focused, Button):
                order = ["#btn-approve-once", "#btn-always-allow", "#btn-deny"]
                try:
                    idx = order.index("#" + str(focused.id))
                except ValueError:
                    return
                step = 1 if event.key == "right" else -1
                target = self.query_one(order[(idx + step) % len(order)], Button)
                if not target.disabled:
                    event.prevent_default()
                    target.focus()


# -- confirm modal (§8.2) ------------------------------------------------------


class ConfirmModal(ModalScreen[bool]):
    """Shared confirm: safe option focused first; Esc = cancel."""

    def __init__(
        self,
        title: str,
        message: str,
        *,
        cancel_label: str = "Cancel",
        accept_label: str = "Delete",
        danger: bool = False,
    ) -> None:
        super().__init__()
        self._title = title
        self._message = message
        self._cancel_label = cancel_label
        self._accept_label = accept_label
        self._danger = danger

    def compose(self) -> ComposeResult:
        with Vertical(id="confirm-dialog"):
            yield Static(self._title, id="confirm-title")
            yield Static(Text(self._message), id="confirm-message")
            with Horizontal(id="confirm-buttons"):
                yield Button(self._cancel_label, id="confirm-cancel")
                accept = Button(self._accept_label, id="confirm-accept")
                if self._danger:
                    accept.add_class("-danger")
                yield accept

    def on_mount(self) -> None:
        self.query_one("#confirm-cancel", Button).focus()

    @on(Button.Pressed)
    def _pressed(self, event: Button.Pressed) -> None:
        self.dismiss(event.button.id == "confirm-accept")

    def on_key(self, event: events.Key) -> None:
        if event.key == "escape":
            event.prevent_default()
            self.dismiss(False)


# -- help overlay (§8.1) -------------------------------------------------------


HELP_TEXT = """\
Global
  ctrl+p            Command palette (every primary action)
  ctrl+s            Session picker (chat) · Save (Settings)
  ctrl+d            Toggle debug drawer (chat)
  esc               Context-sensitive: cancel / deny / close / blur (see ladder in docs/tui)

Chat (input not focused for letter keys)
  Enter             Send prompt (in #input) · toggle tool block (transcript cursor)
  ctrl+enter        Insert newline in input
  up/down (empty)   Recall prompt history
  ?                 This help
  q                 Quit (asks first while a turn runs)
  pageup/pagedown   Scroll transcript / approval detail
  tab / shift+tab   Move focus

Transcript focused
  up/down, j/k      Move block cursor
  enter / space     Expand/collapse tool block at cursor
  home/end          First block / jump to latest

Approval modal
  tab cycles buttons · Deny is focused first · Esc = deny · PgUp/PgDn scroll detail

Session picker
  enter             Open session · / filter · n new · r rename · d delete · esc close

Settings
  ctrl+s            Save · esc close (asks when dirty) · left/right on tab bar switches tab
"""


class HelpModal(ModalScreen[None]):
    def compose(self) -> ComposeResult:
        with Vertical(id="help-dialog"):
            yield Static("Keybindings — Hernnessy", id="help-title")
            with VerticalScroll(id="help-body"):
                yield Static(Text(HELP_TEXT), id="help-text")
            yield Static("PgUp/PgDn scroll · Esc close", id="help-hint")

    def on_mount(self) -> None:
        self.query_one("#help-body", VerticalScroll).focus()

    def on_key(self, event: events.Key) -> None:
        if event.key == "escape":
            event.prevent_default()
            self.dismiss(None)


# -- session picker (§6) --------------------------------------------------------


def _rel_time(iso: str) -> str:
    try:
        then = datetime.fromisoformat(iso)
    except ValueError:
        return iso[:10]
    if then.tzinfo is None:
        then = then.replace(tzinfo=UTC)
    seconds = max(int((datetime.now(UTC) - then).total_seconds()), 0)
    if seconds < 60:
        return "now"
    if seconds < 3600:
        return f"{seconds // 60}m ago"
    if seconds < 86400:
        return f"{seconds // 3600}h ago"
    if seconds < 604800:
        return f"{seconds // 86400}d ago"
    return then.date().isoformat()


class SessionPickerScreen(Screen):
    BINDINGS: ClassVar = [
        Binding("n", "new_session", "New"),
        Binding("r", "rename", "Rename"),
        Binding("d", "delete_session", "Delete"),
        Binding("slash", "filter", "Filter"),
    ]

    def compose(self) -> ComposeResult:
        yield Static("Hernnessy — sessions", id="picker-title")
        filter_input = Input(placeholder="Filter by title…", id="picker-filter")
        filter_input.styles.display = "none"
        yield filter_input
        yield DataTable(id="session-table", cursor_type="row")
        yield Static("", id="picker-detail")
        yield Static("", id="picker-empty")
        rename_input = Input(id="picker-rename")
        rename_input.styles.display = "none"
        yield rename_input
        with Horizontal(id="picker-actions"):
            yield Button("New (n)", id="btn-new-session")
            yield Button("Rename (r)", id="btn-rename-session")
            yield Button("Delete (d)", id="btn-delete-session")
        yield Static("", id="too-small")
        yield Footer()

    def on_resize(self, event: events.Resize) -> None:
        handle_too_small_resize(self, event)

    def on_mount(self) -> None:
        table = self.query_one("#session-table", DataTable)
        table.add_column("Title", width=30)
        table.add_column("Model", width=22)
        table.add_column("Msgs", width=8)
        table.add_column("Updated", width=14)
        self._entries: list[SessionEntry] = []
        self._reload()
        table.focus()

    # -- data ---------------------------------------------------------------

    def _reload(self, query: str = "") -> None:
        app = _app(self)
        entries = app.store.list_entries()
        if query:
            q = query.lower()
            entries = [e for e in entries if q in e.title.lower()]
        self._entries = entries
        table = self.query_one("#session-table", DataTable)
        table.clear()
        empty = self.query_one("#picker-empty", Static)
        if not entries:
            table.styles.display = "none"
            empty.update(
                Text(
                    f'No sessions match "{query}". esc clears the filter.'
                    if query
                    else "No sessions yet\nPress n for a new session, or esc to go back."
                )
            )
            empty.styles.display = "block"
        else:
            table.styles.display = "block"
            empty.styles.display = "none"
            active_id = app.session.id if app.session else None
            for e in entries:
                title = e.title
                if e.id == active_id:
                    title = "● " + title
                if e.error:
                    title += " !"
                table.add_row(
                    title,
                    f"{e.profile}/{e.model}",
                    str(e.message_count),
                    _rel_time(e.updated_at),
                    key=e.id,
                )
        if entries:
            table.move_cursor(row=0)
            self._update_detail(0)
        else:
            self.query_one("#picker-detail", Static).update("")

    def _selected(self) -> SessionEntry | None:
        table = self.query_one("#session-table", DataTable)
        row = table.cursor_row
        if 0 <= row < len(self._entries):
            return self._entries[row]
        return None

    def _update_detail(self, row: int) -> None:
        detail = self.query_one("#picker-detail", Static)
        if not (0 <= row < len(self._entries)):
            detail.update("")
            return
        e = self._entries[row]
        if e.error:
            if e.error.startswith("schema"):
                detail.update(
                    Text(
                        f'! ERROR cannot open "{e.title}": {e.error} newer than supported. '
                        "The file was not modified."
                    )
                )
            else:
                detail.update(
                    Text(
                        f'! ERROR cannot open "{e.title}": file is corrupt. The file was not modified.'
                    )
                )
            return
        detail.update(
            Text(
                f"selected: {e.title} · {e.profile}/{e.model} · {e.message_count} messages · "
                f"updated {_rel_time(e.updated_at)} · schema v{e.schema_version}"
            )
        )

    @on(DataTable.RowHighlighted)
    def _moved(self, event: DataTable.RowHighlighted) -> None:
        self._update_detail(self.query_one("#session-table", DataTable).cursor_row)

    # -- actions --------------------------------------------------------------

    def action_new_session(self) -> None:
        _app(self).new_session()
        self.dismiss()

    def action_filter(self) -> None:
        inp = self.query_one("#picker-filter", Input)
        inp.styles.display = "block"
        inp.focus()

    def _start_rename(self) -> None:
        entry = self._selected()
        if entry is None or entry.error:
            return
        inp = self.query_one("#picker-rename", Input)
        inp.value = entry.title
        inp.styles.display = "block"
        inp.focus()
        inp.cursor_position = len(inp.value)

    def action_rename(self) -> None:
        self._start_rename()

    def action_delete_session(self) -> None:
        entry = self._selected()
        if entry is None:
            return
        app = _app(self)
        message = f"Delete '{entry.title}'? This cannot be undone."
        if app.session is not None and entry.id == app.session.id:
            message += " This session is currently open; it will be closed."
        modal = ConfirmModal(
            "Delete session",
            message,
            cancel_label="Cancel",
            accept_label="Delete",
            danger=True,
        )

        def _done(result: bool | None) -> None:
            if not result:
                return
            app.store.delete(entry.id)
            if app.session is not None and entry.id == app.session.id:
                app.reset_to_new_session()
            self._reload(self.query_one("#picker-filter", Input).value)
            self.query_one("#session-table", DataTable).focus()

        app.push_screen(modal, callback=_done)

    @on(DataTable.RowSelected)
    def _switch(self, event: DataTable.RowSelected) -> None:
        entry = self._selected()
        if entry is None:
            return
        if entry.error:
            self._update_detail(event.cursor_row)
            return
        app = _app(self)
        if app.load_session(entry.id):
            self.dismiss()

    @on(Button.Pressed)
    def _buttons(self, event: Button.Pressed) -> None:
        if event.button.id == "btn-new-session":
            self.action_new_session()
        elif event.button.id == "btn-rename-session":
            self._start_rename()
        elif event.button.id == "btn-delete-session":
            self.action_delete_session()

    @on(Input.Changed, "#picker-filter")
    def _filtered(self, event: Input.Changed) -> None:
        self._reload(event.value)

    @on(Input.Submitted, "#picker-rename")
    def _renamed(self, event: Input.Submitted) -> None:
        entry = self._selected()
        inp = self.query_one("#picker-rename", Input)
        title = event.value.strip()
        if entry is None:
            return
        if not title:
            self.query_one("#picker-detail", Static).update(
                Text("title must not be empty")
            )
            return
        app = _app(self)
        try:
            session = app.store.load(entry.id)
        except SessionCorruptError, SessionSchemaError, OSError:
            return
        session.title = title
        app.store.save(session)
        if app.session is not None and app.session.id == entry.id:
            app.session.title = title
            app.refresh_title()
        inp.styles.display = "none"
        self._reload(self.query_one("#picker-filter", Input).value)
        self.query_one("#session-table", DataTable).focus()

    def on_key(self, event: events.Key) -> None:
        table = self.query_one("#session-table", DataTable)
        if event.key in ("j", "k") and self.focused is table:
            event.prevent_default()
            row = table.cursor_row + (1 if event.key == "j" else -1)
            if self._entries:
                row = max(0, min(row, len(self._entries) - 1))
            table.move_cursor(row=row)
            return
        if event.key != "escape":
            return
        event.prevent_default()
        focused = self.focused
        filter_inp = self.query_one("#picker-filter", Input)
        rename_inp = self.query_one("#picker-rename", Input)
        if focused is rename_inp:
            rename_inp.styles.display = "none"
            self.query_one("#session-table", DataTable).focus()
        elif focused is filter_inp:
            filter_inp.value = ""
            filter_inp.styles.display = "none"
            self._reload("")
            self.query_one("#session-table", DataTable).focus()
        else:
            self.dismiss()


# -- settings (§7) --------------------------------------------------------------


def _field_row(label: str, widget) -> Horizontal:
    return Horizontal(Label(label, classes="field-label"), widget)


class SettingsScreen(Screen):
    BINDINGS: ClassVar = [Binding("ctrl+s", "save_settings", "Save", show=False)]

    def __init__(self) -> None:
        super().__init__()
        self._loading = False
        self._snapshot: object = None
        self._staged_profiles: dict[str, ProviderProfile] = {}
        self._staged_remembered: list[Rule] = []
        self._rule_rows: list[tuple[str, int]] = []
        self._current_profile: str | None = None
        self._deleted_remembered: list[Rule] = []

    # widget accessors -----------------------------------------------------

    def _inp(self, wid: str) -> Input:
        return self.query_one(wid, Input)

    def _sel(self, wid: str) -> Select:
        return self.query_one(wid, Select)

    def _sw(self, wid: str) -> Switch:
        return self.query_one(wid, Switch)

    def _status(self, text: str) -> None:
        self.query_one("#settings-status", Static).update(Text(text))

    # compose ---------------------------------------------------------------

    def compose(self) -> ComposeResult:
        yield Static("Hernnessy — settings", id="settings-title")
        with TabbedContent(id="settings-tabs"):
            with TabPane("Provider", id="tab-provider"), VerticalScroll():
                yield _field_row(
                    "Profile",
                    Horizontal(
                        Select([], id="set-profile"),
                        Button("New", id="btn-new-profile"),
                        Button("Delete", id="btn-delete-profile"),
                    ),
                )
                yield _field_row("Base URL", Input(id="set-base-url"))
                yield _field_row("Model", Input(id="set-model"))
                yield _field_row(
                    "API key env",
                    Horizontal(
                        Input(id="set-api-key-env"),
                        Static("", id="set-api-key-status"),
                    ),
                )
                yield _field_row("Timeout (s)", Input(id="set-timeout"))
                yield _field_row("Retries", Input(id="set-retries"))
                yield _field_row("Context limit", Input(id="set-context-limit"))
                yield Static(
                    "key is read from the environment, never stored here",
                    id="set-provider-note",
                )
            with TabPane("Tools", id="tab-tools"), VerticalScroll():
                for tool_name in ALL_TOOLS:
                    yield _field_row(
                        tool_name,
                        Switch(value=True, id=f"tool-{tool_name}"),
                    )
                yield _field_row("Output limit", Input(id="set-output-limit"))
                yield _field_row("Workspace root", Input(id="set-workspace-root"))
                yield Static(
                    "workspace root applies to the next new session",
                    id="tools-note",
                )
            with TabPane("Permissions", id="tab-permissions"), VerticalScroll():
                yield DataTable(id="rules-table", cursor_type="row")
                yield Button("Delete rule", id="btn-delete-rule")
                yield Static(
                    "last matching rule wins · config rules are read-only here",
                    id="rules-note",
                )
            with TabPane("Subagents", id="tab-subagents"), VerticalScroll():
                yield DataTable(id="agents-table", cursor_type="row")
                yield Static("", id="agents-errors")
                yield _field_row("Concurrency", Input(id="set-subagent-concurrency"))
                yield _field_row(
                    "Max iterations", Input(id="set-subagent-max-iterations")
                )
                yield Button("Reload definitions", id="btn-reload-agents")
            with TabPane("General", id="tab-general"), VerticalScroll():
                yield _field_row("Data dir", Input(id="set-data-dir"))
                yield Static("applies after restart", id="set-data-dir-note")
                yield Static("", id="set-config-paths")
                yield _field_row("Theme", Select([], id="set-theme"))
                yield _field_row(
                    "Reduce motion", Switch(value=False, id="set-reduce-motion")
                )
                yield _field_row(
                    "Debug default", Switch(value=False, id="set-debug-default")
                )
                yield _field_row(
                    "Effective config",
                    VerticalScroll(
                        Static("", id="effective-config-text"),
                        id="effective-config",
                    ),
                )
        yield Static("", id="settings-status")
        yield Static("", id="too-small")
        yield Footer()

    # population -------------------------------------------------------------

    def on_resize(self, event: events.Resize) -> None:
        handle_too_small_resize(self, event)

    def on_mount(self) -> None:
        app = _app(self)
        settings = app.loaded.settings
        self._staged_profiles = {
            name: dataclasses.replace(p) for name, p in settings.providers.items()
        }
        self._staged_remembered = list(app.loaded.remembered_rules)

        profile_select = self._sel("#set-profile")
        options = [(name, name) for name in self._staged_profiles]
        profile_select.set_options(options)
        active_name = settings.active_profile or (
            next(iter(self._staged_profiles), None)
        )
        if active_name in self._staged_profiles:
            profile_select.value = active_name
        self._load_profile(active_name)
        self._current_profile = active_name

        for tool_name in ALL_TOOLS:
            self._sw(f"#tool-{tool_name}").value = settings.enabled_tools.get(
                tool_name, True
            )
        self._inp("#set-output-limit").value = str(settings.tool_output_chars)
        self._inp("#set-workspace-root").value = settings.workspace_root
        self._inp("#set-subagent-concurrency").value = str(
            settings.subagent_concurrency
        )
        self._inp("#set-subagent-max-iterations").value = str(
            settings.subagent_max_iterations
        )
        self._inp("#set-data-dir").value = settings.data_dir or ""
        theme_select = self._sel("#set-theme")
        theme_select.set_options([(n, n) for n in app.theme_names()])
        theme_select.value = (
            settings.theme if settings.theme in app.theme_names() else "textual-dark"
        )
        self._sw("#set-reduce-motion").value = settings.reduce_motion
        self._sw("#set-debug-default").value = settings.debug_default
        self.query_one("#set-config-paths", Static).update(
            Text(
                f"global: {app.loaded.global_path}\nproject: {app.loaded.project_path}"
            )
        )
        self.query_one("#effective-config-text", Static).update(
            Text("\n".join(app.loaded.effective_config_lines()))
        )
        self._reload_rules()
        self._reload_agents()
        self._snapshot = self._form_state()
        try:
            self.query_one("Tabs").focus()
        except NoMatches:
            self._sel("#set-profile").focus()

    def _load_profile(self, name: str | None) -> None:
        self._loading = True
        try:
            profile = self._staged_profiles.get(name or "")
            has = profile is not None
            for wid in (
                "#set-base-url",
                "#set-model",
                "#set-api-key-env",
                "#set-timeout",
                "#set-retries",
                "#set-context-limit",
            ):
                widget = self._inp(wid)
                widget.disabled = not has
                widget.value = ""
            if profile is not None:
                self._inp("#set-base-url").value = profile.base_url
                self._inp("#set-model").value = profile.model
                self._inp("#set-api-key-env").value = profile.api_key_env
                self._inp("#set-timeout").value = str(int(profile.timeout))
                self._inp("#set-retries").value = str(profile.retries)
                self._inp("#set-context-limit").value = (
                    "" if profile.context_limit is None else str(profile.context_limit)
                )
            self._update_env_status()
        finally:
            self._loading = False

    def _update_env_status(self) -> None:
        env_name = self._inp("#set-api-key-env").value.strip()
        status = self.query_one("#set-api-key-status", Static)
        if env_name and os.environ.get(env_name):
            status.update(Text("env: set"))
        elif env_name:
            status.update(Text("env: MISSING — requests will fail until exported"))
        else:
            status.update(Text("env: MISSING — no env var name configured"))

    def _reload_rules(self) -> None:
        app = _app(self)
        table = self.query_one("#rules-table", DataTable)
        if not table.columns:
            table.add_column("Effect", width=8)
            table.add_column("Action", width=14)
            table.add_column("Resource", width=30)
            table.add_column("Scope", width=10)
            table.add_column("Source", width=12)
        table.clear()
        self._rule_rows = []
        groups = [
            ("config", app.loaded.global_rules),
            ("config", app.loaded.project_rules),
            ("remembered", self._staged_remembered),
        ]
        for source, rules in groups:
            for i, rule in enumerate(rules):
                table.add_row(
                    rule.effect,
                    rule.action,
                    rule.resource,
                    rule.scope,
                    source,
                    key=f"{source}:{i}",
                )
                self._rule_rows.append((source, i))
        delete_btn = self.query_one("#btn-delete-rule", Button)
        delete_btn.disabled = True
        if not self._rule_rows:
            self.query_one("#rules-note", Static).update(
                Text(
                    "No rules — defaults apply (reads auto-allowed; "
                    "writes/shell ask). last matching rule wins."
                )
            )

    def _reload_agents(self) -> None:
        app = _app(self)
        table = self.query_one("#agents-table", DataTable)
        if not table.columns:
            table.add_column("Name", width=20)
            table.add_column("Model override", width=20)
            table.add_column("Tools", width=16)
            table.add_column("Status", width=14)
        table.clear()
        for name, defn in sorted(app.definitions.items()):
            table.add_row(
                name,
                defn.model or "—",
                ", ".join(defn.tools) if defn.tools else "all",
                "loaded",
                key=name,
            )
        errors = self.query_one("#agents-errors", Static)
        if app.definition_errors:
            errors.update(Text("\n".join(app.definition_errors)))
            errors.styles.display = "block"
        else:
            errors.update(Text(""))
            errors.styles.display = "none"

    # state / dirty -----------------------------------------------------------

    def _form_state(self) -> object:
        def val(wid: str, cls: type[Widget]) -> object:
            try:
                w = self.query_one(wid, cls)
                return getattr(w, "value", None)
            except NoMatches, AttributeError:
                return None

        return (
            val("#set-profile", Select),
            val("#set-base-url", Input),
            val("#set-model", Input),
            val("#set-api-key-env", Input),
            val("#set-timeout", Input),
            val("#set-retries", Input),
            val("#set-context-limit", Input),
            val("#set-output-limit", Input),
            val("#set-workspace-root", Input),
            val("#set-data-dir", Input),
            val("#set-theme", Select),
            val("#set-reduce-motion", Switch),
            val("#set-debug-default", Switch),
            val("#set-subagent-concurrency", Input),
            val("#set-subagent-max-iterations", Input),
            tuple(val(f"#tool-{t}", Switch) for t in ALL_TOOLS),
            tuple((r.action, r.resource, r.effect) for r in self._staged_remembered),
            tuple(sorted(self._staged_profiles)),
        )

    @property
    def _dirty(self) -> bool:
        return self._snapshot is not None and self._form_state() != self._snapshot

    # events -------------------------------------------------------------------

    @on(Select.Changed, "#set-profile")
    def _profile_changed(self, event: Select.Changed) -> None:
        if self._loading:
            return

        def _after(result: bool | None) -> None:
            if result:
                self._current_profile = (
                    str(event.value) if isinstance(event.value, str) else None
                )
                self._load_profile(self._current_profile)
                self._snapshot = self._form_state()
            else:
                self._loading = True
                self._sel("#set-profile").value = (
                    self._current_profile
                    if self._current_profile is not None
                    else Select.NULL
                )
                self._loading = False

        if self._dirty:
            modal = ConfirmModal(
                "Discard unsaved changes?",
                "Switching profiles discards your edits to the current form.",
                cancel_label="Keep editing",
                accept_label="Discard",
            )
            _app(self).push_screen(modal, callback=_after)
        else:
            self._current_profile = (
                str(event.value) if isinstance(event.value, str) else None
            )
            self._load_profile(self._current_profile)

    @on(Input.Changed, "#set-api-key-env")
    def _env_changed(self) -> None:
        self._update_env_status()

    @on(DataTable.RowHighlighted, "#rules-table")
    def _rule_cursor(self, event: DataTable.RowHighlighted) -> None:
        btn = self.query_one("#btn-delete-rule", Button)
        row = self.query_one("#rules-table", DataTable).cursor_row
        if 0 <= row < len(self._rule_rows):
            source, _ = self._rule_rows[row]
            btn.disabled = source != "remembered"
        else:
            btn.disabled = True

    @on(Button.Pressed)
    def _buttons(self, event: Button.Pressed) -> None:
        bid = event.button.id or ""
        app = _app(self)
        if bid == "btn-new-profile":

            def _create() -> None:
                n = 2
                while f"profile-{n}" in self._staged_profiles:
                    n += 1
                name = f"profile-{n}"
                self._staged_profiles[name] = ProviderProfile(name=name)
                select = self._sel("#set-profile")
                select.set_options([(nm, nm) for nm in self._staged_profiles])
                self._loading = True
                select.value = name
                self._loading = False
                self._current_profile = name
                self._load_profile(name)
                self._status("new profile created (unsaved)")

            if self._dirty:
                modal = ConfirmModal(
                    "Discard unsaved changes?",
                    "Creating a profile discards your edits to the current form.",
                    cancel_label="Keep editing",
                    accept_label="Discard",
                )

                def _after_new(result: bool | None) -> None:
                    if result:
                        _create()

                app.push_screen(modal, callback=_after_new)
            else:
                _create()
        elif bid == "btn-delete-profile":
            current = self._sel("#set-profile").value
            if current is Select.NULL or not isinstance(current, str):
                return
            modal = ConfirmModal(
                "Delete profile",
                f"Delete provider profile '{current}'?",
                cancel_label="Cancel",
                accept_label="Delete",
                danger=True,
            )

            def _done(result: bool | None) -> None:
                if not result:
                    return
                self._staged_profiles.pop(current, None)
                select = self._sel("#set-profile")
                select.set_options([(nm, nm) for nm in self._staged_profiles])
                nxt = next(iter(self._staged_profiles), None)
                self._loading = True
                select.value = nxt if nxt is not None else Select.NULL
                self._loading = False
                self._load_profile(nxt)
                self._current_profile = nxt

            app.push_screen(modal, callback=_done)
        elif bid == "btn-delete-rule":
            table = self.query_one("#rules-table", DataTable)
            row = table.cursor_row
            if not (0 <= row < len(self._rule_rows)):
                return
            source, idx = self._rule_rows[row]
            if source != "remembered":
                return
            rule = self._staged_remembered[idx]

            def _done_rule(result: bool | None) -> None:
                if not result:
                    return
                self._staged_remembered.pop(idx)
                self._deleted_remembered.append(rule)
                self._reload_rules()

            modal = ConfirmModal(
                "Delete rule",
                f"Delete remembered rule {rule.action} {rule.resource} ({rule.effect})?",
                cancel_label="Cancel",
                accept_label="Delete",
                danger=True,
            )
            app.push_screen(modal, callback=_done_rule)
        elif bid == "btn-reload-agents":
            defs, errors = app.runner.reload_definitions()
            app.definitions = defs
            app.definition_errors = errors
            self._reload_agents()
            self._status("agent definitions reloaded")

    # save / close --------------------------------------------------------------

    def _parse_int_field(
        self,
        wid: str,
        label: str,
        *,
        blank_ok: bool = False,
        minimum: int | None = None,
    ) -> int | None:
        widget = self._inp(wid)
        raw = widget.value.strip()
        if blank_ok and raw == "":
            return None
        try:
            value = int(raw)
        except ValueError:
            widget.add_class("-invalid")
            self._status(f'! {label}: expected an integer (got "{raw}")')
            return None
        if minimum is not None and value < minimum:
            widget.add_class("-invalid")
            self._status(f'! {label}: expected an integer >= {minimum} (got "{raw}")')
            return None
        widget.remove_class("-invalid")
        return value

    def action_save_settings(self) -> None:
        app = _app(self)
        loaded = app.loaded
        timeout = self._parse_int_field("#set-timeout", "timeout", minimum=1)
        retries = self._parse_int_field("#set-retries", "retries", minimum=0)
        context_limit = self._parse_int_field(
            "#set-context-limit", "context limit", blank_ok=True, minimum=1
        )
        output_limit = self._parse_int_field(
            "#set-output-limit", "output limit", minimum=1
        )
        concurrency = self._parse_int_field(
            "#set-subagent-concurrency", "concurrency", minimum=1
        )
        max_iter = self._parse_int_field(
            "#set-subagent-max-iterations", "subagent max iterations", minimum=1
        )
        if None in (timeout, retries, output_limit, concurrency, max_iter):
            return
        assert timeout is not None and retries is not None
        assert (
            output_limit is not None
            and concurrency is not None
            and max_iter is not None
        )

        current_name = self._sel("#set-profile").value
        if isinstance(current_name, str) and current_name in self._staged_profiles:
            self._staged_profiles[current_name] = ProviderProfile(
                name=current_name,
                base_url=self._inp("#set-base-url").value.strip(),
                model=self._inp("#set-model").value.strip(),
                api_key_env=self._inp("#set-api-key-env").value.strip(),
                timeout=float(timeout),
                retries=retries,
                context_limit=context_limit,
            )
            active_name: str | None = current_name
        else:
            active_name = next(iter(self._staged_profiles), None)

        new_settings = Settings(
            providers=dict(self._staged_profiles),
            active_profile=active_name,
            theme=str(self._sel("#set-theme").value or "textual-dark"),
            reduce_motion=bool(self._sw("#set-reduce-motion").value),
            debug_default=bool(self._sw("#set-debug-default").value),
            redact_exports=loaded.settings.redact_exports,
            workspace_root=self._inp("#set-workspace-root").value.strip() or ".",
            data_dir=self._inp("#set-data-dir").value.strip() or None,
            max_iterations=loaded.settings.max_iterations,
            tool_output_chars=output_limit,
            subagent_concurrency=concurrency,
            subagent_max_iterations=max_iter,
            enabled_tools={t: bool(self._sw(f"#tool-{t}").value) for t in ALL_TOOLS},
        )
        dirty_profiles = {
            name
            for name, prof in self._staged_profiles.items()
            if loaded.settings.providers.get(name) != prof
        }
        deleted_profiles = set(loaded.settings.providers) - set(self._staged_profiles)
        remembered_final = [
            r for r in loaded.remembered_rules if r not in self._deleted_remembered
        ]
        try:
            save_project_settings(
                loaded,
                new_settings,
                dirty_profiles=dirty_profiles,
                deleted_profiles=deleted_profiles,
            )
            save_remembered(loaded.permissions_path, remembered_final)
        except OSError as e:
            self._status(f"! ERROR could not save: {e}. Your edits are still here.")
            return
        fresh = load_settings(loaded.project_dir.parent)
        loaded.settings = fresh.settings
        loaded.sources = fresh.sources
        loaded.global_raw = fresh.global_raw
        loaded.project_raw = fresh.project_raw
        loaded.global_rules = fresh.global_rules
        loaded.project_rules = fresh.project_rules
        loaded.remembered_rules = fresh.remembered_rules
        self._staged_remembered = list(fresh.remembered_rules)
        self._deleted_remembered.clear()
        app.runner.rebuild_rules()
        app.apply_settings_side_effects()
        self._status("saved ✓")
        self._snapshot = self._form_state()
        self.query_one("#effective-config-text", Static).update(
            Text("\n".join(loaded.effective_config_lines()))
        )

    def on_key(self, event: events.Key) -> None:
        if event.key != "escape":
            return
        event.prevent_default()
        if self._dirty:
            modal = ConfirmModal(
                "Discard unsaved changes?",
                "Your edits will be lost.",
                cancel_label="Keep editing",
                accept_label="Discard",
            )

            def _done(result: bool | None) -> None:
                if result:
                    self.dismiss()

            _app(self).push_screen(modal, callback=_done)
        else:
            self.dismiss()


# -- shared tree helpers ---------------------------------------------------------

__all__ = [
    "ALL_TOOLS",
    "HELP_TEXT",
    "ApprovalModal",
    "ConfirmModal",
    "HelpModal",
    "SessionPickerScreen",
    "SettingsScreen",
]
