# Hernnessy v1 — Textual TUI design spec

- **Status:** **APPROVED (2026-12-07)** — design spec for build; all 19 former open questions (§10) decided by the user on 2026-12-07 (18 confirmations, 1 override: OQ3). Requirements are **APPROVED** and binding. Textual **8.2.8** pin stays (`uv.lock`, unchanged by these decisions).
- **Source requirements:** `docs/requirements/agent-harness.md` (APPROVED v1.0, 2026-12-07) — §1 decisions D1–D17, FR-26…FR-32 (§5.7), §7 screen-flow sketch, §8 data model. Repo constraints: `AGENTS.md`.
- **Designed against:** Python `>=3.14`; **Textual 8.2.8** (pinned: `textual>=8.2.8` in `pyproject.toml`, resolved `8.2.8` in `uv.lock:805-806`); `textual-dev 1.8.0` (dev group, for `textual keys` / `textual run --dev`). Linux only (D16), minimum terminal **80×24**.
- **Scope of this doc:** every v1 screen/flow in requirements §7: chat/session screen, approval modal, command palette, session picker, settings, debug view, help overlay, confirm modal, and the empty/error/loading/too-small states. It decides layout, widgets, TCSS, keybindings, and focus. Product behavior the requirements left open was decided by the user on 2026-12-07 and is recorded as a decision record in §10 (not silent assumptions); the only items left open-ended there are build-verification checks against the installed Textual (§11.1), which are checks, not design questions.

How to read precedence: approved requirements + `AGENTS.md` override the `tui-design` skill's examples. Where the skill's general guidance conflicts with a requirement (e.g. its "degrade at 60 columns" ladder vs NFR-9's 80×24 minimum), the requirement wins and the deviation is noted (§1.6).

---

## 0. Rules handed to build (from requirements + Textual discipline)

1. **Never `print()` inside the running app** — it corrupts the alternate screen. Log via `self.log(...)` / `textual console` or a log file (skill reference `references/ecosystem-python.md` §Debugging).
2. **`compose()` runs once.** Rebuild children with `remove_children()` + `mount(...)` or a `recompose=True` reactive; do not re-yield into a mounted tree.
3. **No blocking I/O on the event thread.** Model streaming, tool execution, session file I/O, and **waiting on `push_screen_wait`** run in `@work` workers (`@work(thread=True)` for blocking sync code). The UI must stay responsive while streaming/running (NFR-1, AC-4).
4. **TCSS type selectors match subclasses** (unlike web CSS). Scope custom widgets with class selectors (`.msg-tool`) where exact targeting matters.
5. **Attributes down, messages up.** Screens set state on widgets; widgets communicate via messages/`@on` handlers.
6. **No token counts or cost anywhere** — not in footer, settings, debug view, or exports (D14). Do not add usage fields to any widget in this spec.
7. **Secrets never reach a widget.** Redaction happens in the data/logging layer before text reaches the debug view, transcript notices, or exports (NFR-3, AC-16, AC-64, AC-67). The settings screen never contains an API-key value field (§7).

---

## 1. Global design system

### 1.1 Layout grid & cell budgeting

All widths are **terminal cells, borders included** (cell width ≠ byte length; CJK/emoji may be 2 cells — build must measure with Textual/Rich cell widths, never `len()`). At 80×24 every control below is visible simultaneously in its steady state; §3–§8 give the per-screen row arithmetic.

| Zone (chat screen) | Rows @24 | Width @80 | Notes |
|---|---|---|---|
| Title bar | 2 (1 text + 1 bottom border) | 80 | Session title left, workspace basename right (§3) |
| Config banner | 0 hidden / 1–3 shown | 80 | Missing-key / no-provider states (§9); eats transcript rows |
| Transcript | `1fr` (14 @24, drawer closed, ≤3-line input) | 80 (79 + scrollbar col when overflowing) | Only flexible zone |
| Debug drawer | 0 hidden / 8 shown | 80 | §3.6 |
| Jump-to-latest button | 0 hidden / 1 shown | auto, docked right above input | AC-56 |
| Input editor | 5 rest (3 text rows) → max 10 (8 text rows) | 80 incl. 2 border cols → 78 text cells | Grows with content lines, caps, then scrolls (§3.4) |
| Status bar | 2 (1 top border + 1 text) | 80 | Activity + model (§3.5) |
| Textual `Footer` | 1 | 80 | Auto-renders active `BINDINGS`; shows a fitting subset |

Fixed chat chrome = 2 + 5 + 2 + 1 = **10 rows**, so the transcript gets 14 rows at 80×24 in the common steady state. Content wraps; nothing clips horizontally (AC-52).

**Larger terminals (AC-53):** the transcript is the only `1fr` zone, so all extra rows go there; all extra columns go to transcript/title/status text (no max-width cap — extra space is used, per AC-53). Input base height, drawer height (8), status/footer heights stay constant at every size. Modals scale by clamping (width `90%` max 72 cells; height `85%` max 20 rows) so they grow until 80×24-ish then stop (§4).

**Below minimum (<80×24):** no partial layout. The app shows only the too-small message (§9). This intentionally overrides the skill's 60-column degradation ladder — NFR-9 fixes 80×24 as the minimum, so a 60-column tmux split gets the too-small screen, not a squeezed layout.

### 1.2 Semantic color tokens (16-color-safe)

Design with tokens; map tokens to ANSI names / Textual theme variables. **No hex/truecolor literals anywhere in the TCSS drafts** — a token that only exists in truecolor is a defect (TF3). Textual theme variables (`$text`, `$accent`, `$error`, `$warning`, `$primary`, `$panel`, `$surface`, `$border`, …) already degrade across color depths; build confirms the exact variable set in 8.2.8 (§11).

| Token | Meaning | 16-color mapping intent | Non-color signal (always present) |
|---|---|---|---|
| `fg` | Primary text | `$text` | — |
| `fg-dim` | Labels, meta, hints | dim SGR on `$text` | smaller role: label text itself |
| `accent` | Focus, cursor block, active tab | `$accent` | bold label + position + cursor glyph |
| `border-idle` | Unfocused panel/input border | `$border` (dim) | border is present but thinner role than focused |
| `error` | Error state word/block | `$error` | `!` prefix + the word `error`/`ERROR` text |
| `warning` | Caution (retries, interrupts) | `$warning` | `!` prefix + state word |
| `success` | Completed tool call | `$success` | the word `done` (never color alone) |
| `selected-row` | Picker/palette cursor row | reverse video (Textual default) | row marker + reversed fg/bg |

Rules: **color is never the only signal** (NFR-11, TF4). Every state has a text word (`idle`, `streaming`, `running tool`, `waiting approval`, `retrying`, `error`, `aborted`, `done`, `denied`, `interrupted`) plus, where space allows, a glyph (`▸`/`▾`, `●`, `!`, `↓`). Focus is shown by cursor position, bold/reverse styling, and border emphasis together — never border color alone.

**NO_COLOR / monochrome:** all meaning above survives with color stripped because it is carried by text words, glyphs, borders, and position. Whether Textual 8.2.8 honors `NO_COLOR` automatically is **unverified** — build confirms as a build check (§11.1; decision OQ16, §10); regardless, the design must remain fully legible if every token maps to the terminal default.

**High contrast (NFR-11):** a registered high-contrast theme with boosted token contrast is required, selectable in Settings (§7) — exact theme name(s) depend on what 8.2.8 provides (build inventory check, §11.1; decision OQ12, §10). **Reduced motion** is an explicit setting (General tab, §7): when on, the spinner becomes a static `…`, no animated glyphs anywhere, and scroll-to-bottom is instant. **Default: off** (motion on), changeable in Settings; **no environment auto-detection** (decisions OQ18, §10).

### 1.3 Focus conventions (apply to every screen)

- Exactly one widget has focus; the focused widget shows cursor and/or bold+accent border. Tab / Shift-Tab cycle in the documented per-screen order; every action is reachable without a mouse (TF7).
- Opening a modal/palette/picker/settings **remembers the previously focused widget**; closing it **returns focus there** (chat: almost always `#input`). This is a testable requirement per screen, not a nicety.
- Modals trap focus: Tab cycles only inside the modal (AC-61).
- Text-entry scoping: printable single-letter bindings (`q`, `?`, `/`, `n`, `r`, `d`, `j`, `k`) are active **only when focus is not in a text input**. Inside an input they type. This resolves the §7 draft's `q`/`?` bindings against AC-57 (typing a prompt must work). See §1.5.

### 1.4 The Esc ladder (single most important key — scoped meaning)

| Scope | `Esc` does | Focus after |
|---|---|---|
| Approval modal | **Deny** (refusal fed to model, AC-34; confirms §11 Q3) | Chat `#input` |
| Confirm modal (§8) | Cancel (safe option) | Returns to invoking widget |
| Help overlay | Close | Previously focused widget |
| Command palette | Close, run nothing | Previously focused widget (`#input`) |
| Session picker, list focused | Close picker | Chat `#input` |
| Session picker, filter focused | Clear filter, focus list | List |
| Settings, clean | Close settings | Chat `#input` |
| Settings, dirty | Open discard-confirm (§8) | Confirm modal |
| Debug drawer open (focus in drawer, else no-op for Esc) | Close drawer | Chat `#input` |
| Chat, turn streaming/tool running, `#input` focused | Cancel turn (stream: AC-6; tool: confirm-then-terminate, AC-7) | Stays `#input` |
| Chat, idle, `#input` focused, empty | Blur input → focus transcript (unlocks `q`/`?`/block keys) | `#transcript` |
| Chat, idle, `#input` focused, non-empty | Blur input → transcript, draft text preserved | `#transcript` |
| Chat, transcript/drawer/button focused | Focus `#input` | `#input` |
| Chat, idle, nothing to cancel | No-op (never a trap, TF1) | Unchanged |

### 1.5 Master keybindings (global/chat scope)

§7's draft bindings are adopted and then scoped as above. Keys are Textual key names (build confirms each name delivers in 8.2.8 — §11).

| Key | Action | Scope | Notes / AC |
|---|---|---|---|
| `ctrl+p` | Open command palette | Everywhere except approval modal (focus trap, AC-61) | Built-in Textual palette (verified §1.7); FR-31/AC-63 |
| `ctrl+s` | Open session picker | Chat screen | §7 draft, kept (decision OQ2, §10) despite known XON/XOFF risk on some terminals; palette "Switch session…" is the **guaranteed fallback path**. In Settings, `ctrl+s` = Save (screen-scoped override, §7) |
| `ctrl+d` | Toggle debug drawer | Chat screen | §7 draft; FR-32 |
| `Enter` | Send prompt | `#input` focused | TextArea inserts newline by default, so send is intercepted in `ChatInput._on_key` (verified pattern §1.7); AC-57 |
| `ctrl+enter` | Insert newline | `#input` focused | AC-57 "documented alternative key" — **decided override OQ3 (§10): `ctrl+enter`, not the previously drafted alternative key**. Delivery is terminal-dependent (kitty protocol vs plain Enter indistinguishability): build verifies with `textual keys` (§11.1); if a target terminal cannot deliver a distinguishable `ctrl+enter`, build escalates back as a design decision — it must not improvise a different key |
| `up` (empty input) | Recall previous prompt | `#input`, text empty | AC-58; `down` past newest returns to empty. Any character edit exits history browsing |
| `esc` | Per Esc ladder (§1.4) | All | AC-6, AC-7, AC-33/34 |
| `tab` / `shift+tab` | Cycle focus (per-screen order) | All screens | TextArea default also moves focus with Tab (verified §1.7) — input tab order must be explicit so this doesn't surprise |
| `pageup` / `pagedown` | Scroll transcript one page | Chat screen (priority over input cursor paging) | Screen-scoped binding; in approval modal scrolls detail (§4) |
| `?` | Open help overlay | Chat, input **not** focused (else types `?`) | §7 draft; footer always shows `? help` (TF2) |
| `q` | Quit | Chat, input **not** focused | §7 draft; **confirm while a turn runs** (§8). Idle: immediate. Palette Quit routes through the same confirm |
| `ctrl+c` | **Not bound by this design** | — | Esc is the documented cancel (AC-6). Build must confirm Textual 8.2.8's default behavior and that it cannot silently kill a running turn without the confirm (OQ4) |

Per-screen keys are in each section's table. Palette reachability is the safety net: every primary action also appears in `ctrl+p` (AC-63), so any single chord failing on a user's terminal is not a keyboard trap.

### 1.6 Clutter audit (applied to this design)

- Borders: title-bar bottom only, input box, status-bar top only. Transcript is borderless (scrollbar only). No panel-in-panel borders anywhere; modals have exactly one border.
- Duplicate signals kept intentionally where they carry distinct info (status word + spinner glyph + footer hints are three different jobs, not one signal repeated).
- Model name appears **only** in the status bar (not duplicated in the title bar, contra the §7 wireframe) — one source, per AC-59.
- Session title appears in the title bar and picker, not in the status bar.
- Chrome at 80×24 = 10 of 24 rows on chat; transcript keeps the majority. Tool blocks are single-line collapsed by default.

### 1.7 Textual API verification status

Designed against **Textual 8.2.8** (`uv.lock`). "Verified" = checked against live Textual docs <https://textual.textualize.io/> on 2026-12-07 (docs may be newer than 8.2.8 — build re-confirms against the installed package, §11). "Reference" = from the repo skill reference `references/ecosystem-python.md`, not re-fetched this session.

| API used in this spec | Status | Source |
|---|---|---|
| Built-in command palette on `ctrl+p`; `ENABLE_COMMAND_PALETTE`, `COMMAND_PALETTE_BINDING`; providers via `textual.command.Provider` (`search`/`discover`/`startup` yielding `Hit`/`DiscoveryHit`), added with `COMMANDS = App.COMMANDS \| {...}`; `App.get_system_commands(screen)` yielding `SystemCommand`; per-screen `COMMANDS`; palette keys ↑/↓ + Enter | **Verified** | Docs: <https://textual.textualize.io/guide/command_palette/> ("Press Ctrl+P…", "enabled by default", provider example) |
| `Markdown.append()`, `Markdown.update()`; `Markdown.get_stream()` combatting the ~20 appends/sec ceiling — "If you append … many times a second, it is possible the widget won't be able to update as fast as you write (occurs around 20 appends per second)" | **Verified** (existence in 8.2.8 still to confirm) | Docs: <https://textual.textualize.io/widgets/markdown/> |
| `TextArea`: only message is `TextArea.Changed` (no `Submitted`); subclass `_on_key` hook with `event.prevent_default()`; `tab_behavior` (Tab moves focus by default); `read_only` + `-read-only` class; undo `ctrl+z` / redo `ctrl+y` | **Verified** | Docs: <https://textual.textualize.io/widgets/text_area/> |
| Pilot: `async with app.run_test(size=(80, 24)) as pilot: await pilot.press(...)`, `pilot.pause()` | **Verified** | Docs: <https://textual.textualize.io/guide/testing/> |
| `ModalScreen`, `dismiss(result)`, `push_screen_wait` **only inside a `@work` worker**; `Footer` auto-renders `BINDINGS`; `Header`; `Static.content` (renamed from `renderable` in 6.0); `Select.NULL` (renamed from `BLANK` in 8.0); `OptionList`, `DataTable`, `ListView`, `Collapsible`, `LoadingIndicator`, `RichLog`, `Switch`, `RadioSet`, `TabbedContent`; theme variables `$text/$accent/$error/…`; `@work`, `@on`, `call_from_thread`; `run_test(notifications=…)` needed to assert toasts | Reference — **build must confirm against installed 8.2.8** | Skill reference `references/ecosystem-python.md` §§Widgets/Layout/Modal screens/Testing/Pitfalls |

Skill-reference facts that shape this design and must hold in 8.2.8 (confirm, §11): `Static.content` not `renderable`; `Select.NULL` not `Select.BLANK`; TCSS type selectors match subclasses; `compose()` runs once.

---

## 2. Screen flow & traceability

```
Startup ──► Chat (most-recent session if any, else empty-session state; decision OQ1, §10)
Chat ──ctrl+s / palette──► Session picker ──Enter──► Chat (restored transcript)
Chat ──palette──► Settings ──Esc──► Chat        Chat ──n (in picker)──► Chat (new empty session)
Chat ──ctrl+d──► debug drawer (in-place)        Chat ──ctrl+p──► palette ──► any primary action
Chat ──ask decision──► Approval modal (blocking) ──► Chat (focus → #input)
Chat ──?──► Help overlay ──Esc──► Chat          Anywhere ──confirm-needed──► Confirm modal ──► caller
Any size <80×24 ──► too-small message (only)
```

| Screen/flow | Section | FRs | ACs |
|---|---|---|---|
| Chat (transcript, input, footer, banner, jump, tool blocks, streaming placeholder) | §3 | FR-26, FR-27, FR-28, FR-29 (+FR-1/2/3/4 surfacing) | AC-52…60, AC-4…12 (UI surface) |
| Debug drawer | §3.6 | FR-32 | AC-64, AC-16 |
| Approval modal | §4 | FR-15, FR-16, FR-17 | AC-31…35, AC-61, AC-62 |
| Confirm modal (shared) | §8.2 | FR-3, FR-23, FR-34 settings | AC-7, AC-49 |
| Command palette | §5 | FR-31, FR-6 | AC-63, AC-15 |
| Session picker | §6 | FR-22…25 (browse/rename/delete surface) | AC-48, AC-49, AC-50 (display) |
| Settings | §7 | FR-6, FR-33, FR-34, FR-35 | AC-15, AC-37, AC-41, AC-65…69 |
| Help overlay | §8.1 | §7 draft `?` | — (discoverability) |
| Empty/error/loading/too-small catalogue | §9 | FR-4, FR-5, FR-20, FR-24 | AC-5…14, AC-16, AC-41, AC-50, AC-66 |

---

## 3. Chat screen (primary screen)

### 3.1 Purpose & satisfies

The one screen the user lives in (D3, D15): transcript + multi-line input + status/keybinding footer. Satisfies **FR-26** (AC-52, AC-53), **FR-27** (AC-54…56), **FR-28** (AC-57, AC-58), **FR-29** (AC-59, AC-60/D17). Surfaces turn lifecycle from FR-1…FR-4 (streaming, abort, retry, context-limit) as transcript states.

State names used below map to data-model message status (`complete|streaming|aborted|error`, §8 of requirements) plus tool status words.

### 3.2 Layout @80×24

```
Hernnessy — fix parser ······························· build-harness   row 1  title-bar text
────────────────────────────────────────────────────────────────────────  row 2  title-bar bottom border
you> fix the failing test in tests/test_parser.py                       row 3
                                                                        row 4
assistant                                                               row 5
I'll look at the test first, then run it.                             row 6
▸ read_file · tests/test_parser.py · done                             row 7  tool block, collapsed
▸ shell · uv run pytest tests/test_parser.py · running…               row 8  tool block, running
                                                                        row 9
… transcript scrolls here (14 rows visible: rows 3–16) …                rows 10–15
                                                                        row 16 (last visible transcript row)
┌──────────────────────────────────────────────────────────────────────┐  row 17 input border top
│run the parser tests and fix▌                                         │  row 18 input text (78 cells inside border)
│                                                                      │  row 19
│                                                                      │  row 20
└──────────────────────────────────────────────────────────────────────┘  row 21 input border bottom
────────────────────────────────────────────────────────────────────────  row 22 status-bar top border
⠋ running tool · shell ··························· openai/gpt-x       row 23 status-bar text (80 cells, no truncation of activity)
^P palette  ^S sessions  ^D debug  ? help  esc cancel                   row 24 Textual Footer (subset of bindings)
```

Row map (steady state, drawer closed, input ≤3 lines): title 2 + transcript 14 + input 5 + status 2 + footer 1 = **24**. Banner shown: transcript shrinks by the banner's 1–3 rows. Jump button shown: transcript −1. Drawer open: transcript 6 visible (§3.6). Input grows to max 10 rows: transcript shrinks accordingly (min-height 3 on transcript; in the pathological drawer+max-input+banner combination the transcript may compress to 3 rows, but **no control is ever lost** — input, Esc, footer remain).

**Border/cell budget:** title text 80 cells (truncate title, then workspace, with `…` = 1 cell). Input widget 80 wide incl. 2 border cells → **78 text cells**, no line-number gutter (`show_line_numbers=False` — gutter cells are wasted prompt space at 80 cols). Status bar: activity segment max 44 cells (detail truncated with `…`), model right-aligned in the remainder; activity text is never truncated (AC-59). Transcript content width = 80, minus 1 scrollbar cell when scrollable.

**Larger sizes:** transcript absorbs all extra rows/cols; input stays 5 rows until content grows it (max 10 at any size); drawer stays 8 rows (§1.1).

### 3.3 Widget tree

```
Screen#screen-chat
├─ Static#title-bar                     §7 wireframe title; text composed by screen
├─ Static#chat-banner                   hidden unless blocking config state (§9); wraps, height auto
├─ VerticalScroll#transcript            can_focus=True; block-cursor navigation (§3.7)
│   ├─ Static.msg.msg-user              "you> …" (wrapped as one block)
│   ├─ Vertical.msg.msg-assistant       label Static.msg-label + Markdown.msg-body
│   ├─ Collapsible.msg-tool             title = "▸ <tool> · <summary> · <status>"; collapsed default
│   │   └─ RichLog.tool-output          expanded output (tail while running)
│   ├─ Static.msg-notice                system/transition notices (retry done, migrated, skipped defs…)
│   ├─ Static.msg-error                 model/provider/context errors; `!` prefix + ERROR word
│   └─ LoadingIndicator#transcript-loading  hidden except session load (§9)
├─ VerticalScroll#debug-drawer          hidden unless debug on (§3.6)
│   └─ RichLog#debug-log
├─ Button#jump-latest                   hidden unless scrolled-up-while-active (AC-56); label "↓ jump to latest"
├─ ChatInput(TextArea)#input            subclass overrides _on_key for send/history (§3.4)
├─ Static#status-bar                    one text line: activity · detail … model
└─ Footer#footer                        Textual Footer over screen+app bindings
```

Message blocks are appended in execution order (AC-3) and **never rebuilt per token** (NFR-10): a streaming assistant message owns one `Markdown` widget fed incrementally; a tool block is created only when its arguments finish (§3.3.1). Session restore mounts the same block types from the saved record (AC-48).

#### 3.3.1 Transcript block grammar (exact text rules)

| Block | Rendering rule |
|---|---|
| User | Label line inside block: `you> <text>` wrapped at content width. Trailing block spacing 1 blank row between blocks |
| Assistant, streaming | Header `assistant` (dim/bold) + body appending via `Markdown.get_stream()` if present in 8.2.8, else `Markdown.append()` **batched to ≤10 appends/sec** (docs warn the widget falls behind around 20/sec — §1.7). Trailing cursor glyph `▌` at body end while streaming (static glyph, not a blink — reduced-motion safe), removed on completion |
| Assistant, complete | Header `assistant`. Malformed Markdown must not crash (AC-54): build wraps parsing so failure falls back to a plain-text block with the raw source |
| Assistant, aborted | Header `assistant (aborted)`; partial text kept (AC-5/6) |
| Assistant, error | Header `assistant (error)` + following `.msg-error` block: `! ERROR · <provider status code if any> · <redacted message>` (AC-16) |
| Tool, arguments streaming | **No transcript block exists yet** (D17/AC-60). Footer activity reads `calling <tool>…` (§3.5). Raw partial JSON is never shown anywhere on this screen |
| Tool, arguments complete → executing | `Collapsible` appears, collapsed, title `▸ <tool> · <one-line summary> · running…`. Output accumulates in `RichLog` (tail) while running |
| Tool, done | Title status word `done`; glyph stays `▸`/`▾` per expansion. Summary one line: shell = command (truncated `…`), write/edit/read = path, grep = pattern in path, glob/list = pattern/path |
| Tool, error / denied / interrupted | Status words `error` / `denied` / `interrupted` (denied = approval refused, AC-34; interrupted = cancelled running tool, AC-7 — never shown as success). Error blocks use the `error` token **and** the word |
| Tool output truncation | Output above the configured limit is truncated deterministically with a final marker line stating how much was omitted (FR-13/AC-29), e.g. `… truncated: 4,120 more bytes omitted`. Marker is text, survives NO_COLOR |
| Notice | `Static` one-line (wrapped) system line: max-iterations stop (AC-9), retry success, schema migration (AC-50), skipped agent definitions (AC-41), export completion (§5). Prefix `·` for neutral, `!` for attention |
| Context limit | `.msg-error` block, guidance copy in §9 (AC-12). No request was sent; block says so |

Subagent runs (FR-19…21): only the returned result + metadata enter this transcript as a tool block for the delegation call; child intermediate messages are **never** mounted here (AC-45). AC-39's "separate model call" is invisible in the parent transcript beyond that block.

#### 3.3.2 Scrolling & jump-to-latest (AC-56)

- At-bottom (following): new content auto-scrolls to bottom (anchor the scroll container only while already at bottom).
- User scrolls up mid-stream: **never force-scroll**; appends continue below the fold; `#jump-latest` appears docked above the input. It disappears when the user returns to bottom by any means (scroll, `End` in transcript, jump activation).

### 3.4 Input editor (FR-28)

- `ChatInput(TextArea)`, `show_line_numbers=False`, no syntax language (plain prompt text). Height: 5 rows (3 text rows) at rest, +1 per additional content line up to 10 rows (8 text rows), then internal scrolling. At width 80 the text cell budget is 78.
- `Enter` sends (intercepted in `_on_key`, then `prevent_default()`), `ctrl+enter` inserts newline (AC-57; override decision OQ3, §10 — delivery caveat in §1.5). Placeholder hint when empty is *footer + title-adjacent help*, not placeholder text inside the box (TextArea placeholder support is build-confirm; do not depend on it — §11).
- History (AC-58): successful sends are pushed to an in-memory history list (current app run; persistence across restarts is **not** in the requirements — do not invent it, OQ). With the input **empty**, `up` recalls the most recent, `up` again walks back, `down` walks forward, past-newest returns to empty. Committing any character edit exits browsing (index reset). Recall never sends; the user edits then presses Enter.
- While a turn is active the input stays **editable** (AC-4 responsiveness) but **sending is blocked**: Enter leaves text intact and the status detail shows `turn in progress — esc cancels` (§3.5). No queuing is invented (OQ5). While an approval is pending the modal owns the keyboard entirely (§4).
- Empty/whitespace-only Enter: no-op (no empty user block, no model call).

### 3.5 Status bar & footer (FR-29)

`#status-bar` text grammar (single line, `.content` asserted by Pilot tests — build uses `Static.content`, the 8.x API):

```
[spinner] <activity>[ · <detail>] .............................. <provider>/<model>
idle
streaming
running tool · shell            (detail = tool name)
calling shell…                  (D17 args-streaming placeholder; AC-60 — activity word is the placeholder itself)
waiting approval · shell
retrying · attempt 2/3          (AC-10 attempts visible)
error                           (blocking banner states, §9)
```

- Activity words are exactly AC-59's set plus `calling <tool>…` (AC-60) and `error` for blocking config states. After a turn ends (complete/aborted/error) activity returns to `idle`; the outcome lives on the transcript block label (§3.3.1).
- Spinner: prefix glyph cycles `⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏` every ~120 ms while activity ≠ idle, driven by a `set_interval` in a worker-safe way; with reduced motion on, a static `…` replaces the cycle (§1.2). Pilot asserts the activity **word**, not the frame.
- Right segment: `<provider>/<model>` of the active profile (AC-15/AC-59), truncated from the left with `…` if it would collide with the 44-cell activity budget. **No tokens, no cost, no counts** (D14).
- `Footer` widget renders screen/app bindings (palette, picker, debug, help, cancel, quit). Build marks only chat-relevant bindings `show=True` so the 80-cell row fits the §3.2 sketch; the full list lives in Help (§8.1).

### 3.6 Debug drawer (FR-32)

- Toggle `ctrl+d` (chat) or palette "Toggle debug drawer". In-place, **height 8 rows**, between transcript and jump button; transcript shrinks from 14 → 6 rows at 24 (honest cost of the drawer at minimum size; Esc/`ctrl+d` closes). Title row inside drawer: top border + `debug · raw traffic (secrets redacted)` label — the word *redacted* is the non-color reassurance.
- Content: `RichLog#debug-log` inside `VerticalScroll#debug-drawer`, one entry per traffic record, soft-wrapped (long JSON wraps at 79 cells rather than horizontal scroll — inspection stays keyboard-only):
  - `12:01:03 → request  openai/gpt-x  POST /chat/completions` then body lines
  - `12:01:05 ← response 200 …` / `← response 500 …` (status code visible, AC-16)
  - `tool→ shell  uv run pytest …` / `tool← exit 1, 248 bytes`
  - Retry attempts logged here too (AC-10 "status/log").
- Secrets are replaced with `•••` **before** a record reaches this widget (data layer). Pilot asserts a canary secret never appears (§3.10).
- Opening the drawer **does not move focus** (typing continues in `#input`). The drawer is one Tab stop when open (§3.7). No filter/clear/copy controls are specified — not in the requirements (OQ).

### 3.7 Focus order & keyboard-only paths (chat)

Tab order (Shift-Tab reverses): `#input` → `#jump-latest` (only when visible) → `#transcript` → `#debug-drawer` (only when open) → back to `#input`. Initial focus on mount/return: `#input`.

- Transcript focused: `up`/`down` (and `j`/`k`) move the block cursor (`.‑cursor` class: bold label + left accent border + scrolls block into view); `enter`/`space` toggles the cursor block if it is a tool block (expand/collapse, AC-55 keyboard path); `home`/`end` first block / jump-to-latest; `pageup`/`pagedown` page the scroll. Tool `Collapsible`s are **excluded from Tab order** (`can_focus=False` path; build confirms the 8.2.8 mechanism, §11) — mouse click on a header may also toggle (enhancement only, TF7).
- Jump button activation: scrolls to bottom, follow-tail resumes, **focus returns to `#input`** (documented focus jump; tested).
- Every chat action has a keyboard path: send/modify (`#input`), cancel (Esc), palette (`ctrl+p`), picker (`ctrl+s`), debug (`ctrl+d`), help (`?` from transcript focus, or palette), expand any tool block (transcript cursor), jump (button/`end`), quit (`q` from transcript focus or palette, confirm if running).

### 3.8 TCSS draft (chat)

```css
/* Tokens only (@1.2). ANSI names + theme vars; no hex literals. */
#title-bar { height: 2; border-bottom: tall $border; padding: 0 1; }
#chat-banner { height: auto; padding: 0 1; color: $error; text-style: bold; }
#transcript { height: 1fr; min-height: 3; scrollbar-size-vertical: 1; }
.msg { padding: 0 1; margin-bottom: 1; }
.msg-user { color: $text; }
.msg-label { color: $text; text-style: bold dim; }
.msg-assistant.-cursor .msg-label,
.msg-tool.-cursor .msg-label { color: $accent; text-style: bold; }
.msg blockquote { border-left: tall $accent; padding-left: 1; }
.msg-error { color: $error; }
.msg-notice { color: $text; text-style: dim; }
.msg-tool { border-left: tall $border; }
.msg-tool.-cursor { border-left: tall $accent; }
Collapsible.msg-tool > .title { text-style: bold; }
#jump-latest { height: 1; align-horizontal: right; margin: 0 1; }
#input { height: 5; max-height: 10; border: tall $border; padding: 0 1; }
#input:focus { border: tall $accent; }
#status-bar { height: 2; border-top: tall $border; padding: 0 1; }
#debug-drawer { height: 8; border-top: tall $border; padding: 0 1; }
Screen#screen-chat.-too-small #title-bar,
Screen#screen-chat.-too-small #transcript,
Screen#screen-chat.-too-small #input,
Screen#screen-chat.-too-small #status-bar { display: none; }
#too-small { display: none; align: center middle; }
Screen#screen-chat.-too-small #too-small { display: block; }
```

Notes for build: `border-bottom`/`border-top` side borders, `min-height`, and `-cursor` styling are all to be confirmed against 8.2.8 (§11); the **budgets in §3.2 are binding even if a property name differs**.

### 3.9 States (chat)

| State (requirements §7 list) | Surface |
|---|---|
| empty session | `.msg-notice` block: `New session · <provider>/<model>` + `Type below. Enter sends, Ctrl+Enter inserts a newline. ctrl+p commands · ctrl+s sessions · ctrl+d debug · ? help` (no synthetic messages) |
| loading (session switch/startup restore) | `#transcript-loading` centered in transcript; status detail `loading session…`; input disabled until mounted, then focus `#input` |
| streaming | Assistant block grows; activity `streaming`; input editable, send blocked |
| calling tool (args streaming) | **No block**; activity `calling <tool>…` (D17) |
| running tool | Collapsed block `running…`, output tailing inside; activity `running tool · <tool>` |
| waiting approval | Modal (§4) over chat; activity `waiting approval · <tool>` visible behind modal edges |
| retrying | Activity `retrying · attempt n/m`; debug-log lines |
| aborted (stream) | Block label `(aborted)`; activity → `idle` |
| tool cancelled | Confirm (§8.2) → block `interrupted`; activity → `idle` |
| error (mid-stream / provider / context / max-iter) | Partial kept + `(error)` label or `! ERROR …` block; guidance copy §9; session stays usable (AC-8) |
| complete | Label plain `assistant`; activity `idle`; focus stays `#input` |
| approval-pending | §4 (chat is inert beneath; nothing on chat can be activated) |

### 3.10 Accessibility notes (chat)

- State words in footer + block headers carry all status; spinner glyph and color are reinforcement only.
- Focus: input cursor + accent border; transcript block cursor = bold label + left border + scroll position (survives NO_COLOR).
- Reduced motion: static `…` spinner, reduced-motion also disables any smooth-scroll animation build may enable.
- 78-cell input text width and 80-cell title/status budgets assume worst-case 2-cell glyph fallbacks still truncate by **cells** (build uses Rich/Textual width measurement, never `len()`).

### 3.11 Pilot scenarios — chat (QA hand-off)

Harness assumption (NFR-6): build provides a fake provider + seeded sessions/config for tests; exact factory API is build's choice. All scenarios: `run_test(size=(80, 24))`, assert on widget `.content`/classes after `await pilot.pause()`.

| ID | Scenario | Asserts |
|---|---|---|
| P-CHAT-01 | Launch at 80×24, idle empty session | `#title-bar`, `#transcript`, `#input`, `#status-bar`, Footer all visible; heights sum to 24; empty-session notice present; footer contains model, not any token/cost figure |
| P-CHAT-02 | Type prompt, press `enter` with fake provider returning final text | User block + assistant Markdown mounted; activity returns `idle`; input cleared, still focused |
| P-CHAT-03 | Type line, press `ctrl+enter`, type second line, `enter` | Sent user block contains embedded newline (AC-57). **Tripwire (OQ3 override): if pilot/terminal cannot deliver a distinguishable `ctrl+enter` (kitty protocol vs plain Enter), record the result and escalate as a design decision — do not silently change the key** |
| P-CHAT-04 | Send two prompts; empty input; `up`, `up`, `down`, `down` | Input shows prompt2, prompt1, prompt2, empty (AC-58); nothing sent |
| P-CHAT-05 | Fake provider streams in 3 chunks with delays; while streaming type in input | Text appears incrementally; input accepts typing; Enter blocked with `turn in progress` status detail; no queue created |
| P-CHAT-06 | Fake provider streams a tool call's arguments slowly | Mid-args: `#status-bar` contains `calling <tool>…`; **no** `.msg-tool` block and no `{` partial JSON anywhere in transcript text. On completion: collapsed block appears, status `running…`, then `done` |
| P-CHAT-07 | Stream long output; press `pageup` twice mid-stream; let stream finish | Scroll position unchanged by appends (AC-56); `#jump-latest` visible; activate it → at bottom, button hidden, focus `#input` |
| P-CHAT-08 | Streaming; press `escape` | Within the test's pause, no further text appended; block header `(aborted)`; status `idle`; next prompt sends normally (AC-6/8) |
| P-CHAT-09 | Tool running (fake long tool); `escape` → confirm modal → activate Terminate | Block status `interrupted`, never `done`; fake tool observes termination (AC-7) |
| P-CHAT-10 | Transcript focus: `tab` to transcript, `down` to a tool block, `enter` | Block gets `-cursor`; output expands; `enter` again collapses (AC-55 keyboard path) |
| P-CHAT-11 | Tool output > limit (fake) | Collapsed/expanded output ends with truncation marker stating omitted size (AC-29) |
| P-CHAT-12 | Fake provider returns malformed Markdown (`# `, unclosed fence) | App alive; raw text legible; no exception (AC-54) |
| P-CHAT-13 | Context limit configured tiny; send prompt | No request sent (fake records none); `! ERROR` block with §9 guidance; status `idle` (AC-12) |
| P-CHAT-14 | Retryable 500 twice then success | Status shows `retrying · attempt 2/3` progression; final answer renders; attempts in debug log (AC-10) |
| P-CHAT-15 | Resize to (79, 24) and (80, 23) | Only `#too-small` visible with current size text; resize back restores chat |

---

## 4. Approval modal

### 4.1 Purpose & satisfies

Blocks the turn with **no timeout** (D5) whenever policy decides `ask` (FR-16/AC-33): shows the exact action and offers allow-once / always-allow (project) / deny. Satisfies **FR-30** (AC-61, AC-62) and surfaces FR-15's deciding rule (AC-31). Denial (incl. Esc) never executes the tool; the refusal is fed back to the model in the same turn (AC-34). "Always allow" writes a per-project remembered rule, never global (AC-35).

### 4.2 Layout @80×24

Modal container: width **72 cells** (90% of 80, max 72), height **20 rows** (max 85% of terminal height), centered; chat visible in the 2-row strips top/bottom and 4-cell margins. Rows inside dialog: title 2 (text + bottom border) · meta 2 · detail `1fr` (~12) · hint 1 · buttons 3 (button borders included) ≈ 20.

```
    ┌──────────────────────────────────────────────────────────────────┐
    │ Approval required                                                │
    │ shell · requested by parent session · rule: ask (no matching …)  │  meta (≤2 rows, wraps)
    │ ┌──────────────────────────────────────────────────────────────┐ │
    │ │ uv run pytest -q tests/test_parser.py && git diff           │ │
    │ │                                                              │ │  detail scroll (whole action,
    │ │ … full command / diff / content, scrollable (AC-62) …        │ │  PgUp/PgDn from any focus)
    │ │                                                              │ │
    │ └──────────────────────────────────────────────────────────────┘ │
    │ PgUp/PgDn scroll · ←/→ choose · Enter confirm · Esc = deny       │  hint
    │ [ Approve once ]  [ Always allow (project) ]  [ Deny (Esc) ]     │  buttons; Deny focused at open
    └──────────────────────────────────────────────────────────────────┘
```

Detail grammar by tool (the *exact* action, AC-33):

| Tool | Detail body |
|---|---|
| `shell` | Working directory line (`cwd: <workspace>`) + full command verbatim, soft-wrapped, **never truncated horizontally**; vertical scroll for long commands (AC-62) |
| `write_file` | Target path line + full new content |
| `edit_file` | Target path line + unified-style diff: removed lines prefixed `- `, added `+ `, context `  ` (non-color signal; color may additionally tint, never instead) |
| other tools reaching `ask` (e.g. outside-workspace read refused/asked per rule) | Path/pattern + arguments summary, verbatim |

Previews longer than the configured output limit are truncated with an explicit marker (`… preview truncated — N more lines; full action runs only if approved`) so a 10k-line write cannot build a 10k-widget modal. Title/meta grammar: `Approval required` · `<tool> · requested by <parent session|subagent NAME> · rule: <source>` where `<source>` names the deciding rule or `ask (no matching rule — default for writes/shell)` (AC-31). Approvals raised by a subagent surface immediately in this modal, labelled `requested by subagent <name>` (decided OQ13, §10); the label is presentational only — permission intersection (AC-38) is enforced in the core, not the UI.

**Larger sizes:** dialog clamps at 72×20 (§1.1); detail area stays 20-row dialog with internal scroll — extra terminal space goes to chat behind (§1.1 AC-53 applies to the chat layout; modals deliberately do not grow unbounded).

### 4.3 Widget tree & contract

```
ModalScreen#modal-approval  (generic result: "once" | "always" | "deny")
└─ Vertical#approval-dialog        (border tall, padding 0 1)
   ├─ Static#approval-title        "Approval required"
   ├─ Static#approval-meta         tool · requested-by · deciding rule
   ├─ VerticalScroll#approval-detail   can_focus=True
   │   └─ Static#approval-detail-text  (or RichLog; plain text, no Markdown re-interpretation)
   ├─ Static#approval-hint
   └─ Horizontal#approval-buttons
       ├─ Button#btn-approve-once     "Approve once"
       ├─ Button#btn-always-allow     "Always allow (project)"
       └─ Button#btn-deny             "Deny (Esc)"   ← initial focus (AC-61)
```

Build contract: the agent loop worker `await`s `push_screen_wait(ApprovalModal(...))` (worker-only pattern, §1.7); result `"always"` persists the remembered rule (project scope, AC-35/37) **before** executing; `"deny"`/Esc dismisses with `"deny"` and execution never starts (AC-34/36). The chat footer behind the modal already reads `waiting approval` (§3.5).

### 4.4 Keybindings & focus

| Key | Action | Scope |
|---|---|---|
| `tab` / `shift+tab` | Cycle: detail → Approve once → Always allow → Deny → detail… | Modal (trapped) |
| `left`/`right`/`up`/`down` | Move between buttons | Button focused |
| `up`/`down`, `pageup`, `pagedown`, `home`, `end` | Scroll detail | Detail focused; `pageup`/`pagedown` scroll detail from **any** modal focus (AC-62 path regardless of focus) |
| `enter` / `space` | Activate focused button | Button focused |
| `esc` | **Deny** (immediate, no second confirm — deny is the safe direction) | Modal |

Initial focus: `#btn-deny` (AC-61) — set explicitly on mount, independent of DOM order. On any dismissal focus returns to chat `#input`. No letter accelerators (`a`/`d`/…): buttons + arrows + Enter + Esc are the complete, discoverable set; button labels carry the hints.

### 4.5 TCSS draft

```css
#approval-dialog { width: 90%; max-width: 72; height: 85%; max-height: 20;
                   border: tall $accent; padding: 0 1; background: $surface; }
#approval-title { height: 2; border-bottom: tall $border; text-style: bold; }
#approval-detail { height: 1fr; border: tall $border; padding: 0 1; }
#approval-buttons { height: 3; }
#approval-buttons Button { margin-right: 1; }
#btn-deny:focus { text-style: bold; }
```

### 4.6 States

| State | Behaviour |
|---|---|
| approval-pending | Modal up, turn blocked indefinitely (D5 — no timer widget, no auto-dismiss) |
| loading (detail preparing) | Detail shows `preparing preview…` until diff/content built; buttons disabled until ready (deny path via Esc still dismisses — build keeps Esc live even while detail builds) |
| error (preview build fails) | Detail shows `! ERROR preparing preview: <redacted reason>`; default focus still Deny; approving from a failed preview is impossible except Deny/Esc |
| complete | Dismissed; transcript tool block appears with `denied` or proceeds to `running…` |

### 4.7 Accessibility notes

Decision rests on reading the action: detail is plain selectable text (no Markdown interpretation of untrusted tool args), PgUp/PgDn work from any focus so the whole action is reachable without first hunting the scroll focus stop; Deny is both initially focused and the Esc target, so the safest action is the zero-effort one. Diff +/- prefixes carry meaning without color.

### 4.8 Pilot scenarios — approval

| ID | Scenario | Asserts |
|---|---|---|
| P-APR-01 | Policy `ask` for shell; fake loop triggers approval | Modal mounted; `#btn-deny` is focused widget; `#status-bar` (behind) reads `waiting approval`; meta names rule source |
| P-APR-02 | Press `escape` | Result deny; fake shell tool **never invoked**; transcript block `denied`; loop continues in same turn (model receives refusal — fake asserts) (AC-34) |
| P-APR-03 | `tab` cycle ×4 | Focus never leaves modal; lands back on detail; `enter` on Approve once executes tool once (AC-61 trap) |
| P-APR-04 | Activate Always allow | Remembered rule created (project scope); appears in Settings→Permissions with source `remembered`; second identical ask is now auto-allowed (AC-35) |
| P-APR-05 | Long command (200 lines joined), open modal, `pagedown` ×3 from a button focus | Detail scroll offset moved; tail of command reachable/inspectable (AC-62) |
| P-APR-06 | `edit_file` ask | Detail contains `- <old>` and `+ <new>` lines for the exact edit |
| P-APR-07 | Close via Deny button | Focus returns to `#input`; no approval timeout fires (fake clock advance produces no dismissal) |

---

## 5. Command palette (`ctrl+p`)

### 5.1 Purpose & satisfies

FR-31/AC-63: one shortcut reaching **every primary action** — new session, switch session, switch model, settings, toggle debug, cancel turn — plus export and reload (FR-25/FR-35 surfaces). Also the keyboard-trap safety net for any chord a terminal drops (§1.5).

### 5.2 Mechanism (Textual-native, verified §1.7)

Use the **built-in palette** (`ctrl+p` default; do not disable it): add a `HernnessyCommands(Provider)` via `COMMANDS = App.COMMANDS | {HernnessyCommands}` for app-wide hits, and chat-screen-scoped hits via the screen's `COMMANDS` (e.g. Cancel turn only when chat is active). Providers implement `discover()` (empty-query list — must be cheap: precomputed titles/models at `startup()`) and `search(query)` yielding `Hit`s with the fuzzy matcher. `shutdown()` releases provider state. Alternatively `get_system_commands()` may carry static entries; the **command list below is binding, the mechanism is build's choice** between these two verified paths.

Palette internals (search input, ↑/↓, Enter, Esc, layout at 80×24) are Textual's — no custom widget tree is specified or needed. Expected shape:

```
┌──────────────────────────────────────────────────────────────────────┐
│ Search commands…                                                     │  palette input (Textual)
│ ▸ New session                                                        │  discover list; ▸ = cursor row
│   Switch session…                                                    │
│   Switch model: openai · gpt-x                                       │
│   Settings                                                           │
│   Toggle debug drawer (ctrl+d)                                       │
│   Cancel turn (esc)            ← only while a turn is active         │
└──────────────────────────────────────────────────────────────────────┘
        (chat dimmed behind; Esc closes, focus returns to #input)
```

### 5.3 Command inventory (binding)

| Palette title (pattern) | Action | Discover? | Context rule |
|---|---|---|---|
| `New session` | Close picker-none; reset chat to new empty session (current session stays on disk) | Yes | Disabled while turn active/approval pending: hit help text `cancel the turn first (esc)` (OQ6) |
| `Switch session…` | Open session picker (§6) | Yes | Same turn-active rule |
| `Switch to session: <title>` | Direct switch for each saved session (recency order; discover shows ≤5 most recent, search finds all) | ≤5 | Same rule; corrupted/newer-schema sessions listed but activation shows §9 error (AC-50) |
| `Switch model: <profile> · <model>` | Set active profile/model (AC-15); footer updates on return to chat | Yes (one per profile) | Applies from next turn; a running turn keeps its snapshot |
| `Settings` | Open settings (§7) | Yes | Allowed during turn (edits stage; Save persists config) |
| `Toggle debug drawer` | §3.6 | Yes | Chat only |
| `Cancel turn` | Same path as Esc (stream: abort; tool: §8.2 confirm) | **Only when a turn is active** | Hidden otherwise |
| `Jump to latest` | §3.3.2 | Only when jump button would show | Chat only |
| `Export session (Markdown)` / `(JSONL)` | Write export §9/AC-51 to `<data_dir>/exports/<session-id>.md/.jsonl` (overwrite same id+format); transcript notice with path | Yes | Redaction setting honored (data layer); no-op notice `no session to export` when empty |
| `Reload agent definitions` | Re-run definition loading (FR-35) | Yes | Invalid defs → §9 notice |
| `Help / keybindings` | Help overlay (§8.1) | Yes | — |
| `Quit` | §8.2 confirm-while-running, then exit | Yes | Routes through the **same** confirm as `q` (built-in system Quit must not bypass it) |

Textual's default system commands (`Theme…`, `Screenshot`, `Keys`) may remain; if kept, Quit is overridden as above. Focus: palette opens with its input focused (Textual); Esc/activation returns focus to the widget focused before opening (`#input` normally) — **asserted by test**, build explicitly restores if the framework doesn't.

### 5.4 Keybindings & focus

`ctrl+p` opens (all screens except approval modal, picker rename editing, and settings text fields — in those, palette is unavailable rather than stealing a chord mid-edit; Esc back to a palette-available focus is always ≤2 keys). Inside: ↑/↓ select, Enter run, Esc close-run-nothing. Focus return: pre-palette widget.

### 5.5 States

Empty search result: Textual's no-hits line (no custom empty state needed). Provider error: logged, palette stays usable (Textual isolates provider errors by design, §1.7). Turn-active: context rules in §5.3 table (hits hidden/disabled with reason text, never silently missing for discover-listed actions — Cancel is the one discover-hidden exception, by design).

### 5.6 Accessibility notes

Palette is the discoverability backbone (TF2 complement to footer `? help`): every action is type-to-find, single input focus, arrows only — the most screen-reader- and motor-friendly surface in the app. Hit help strings carry shortcut hints.

### 5.7 Pilot scenarios — palette

| ID | Scenario | Asserts |
|---|---|---|
| P-PAL-01 | `ctrl+p`, type `new session`, `enter` | Palette closes; chat shows empty-session state; focus `#input` |
| P-PAL-02 | Open palette idle vs mid-stream | `Cancel turn` absent idle, present streaming (discover) |
| P-PAL-03 | `ctrl+p` → `switch model` → profile hit → `enter` | Footer model segment updates (AC-15) |
| P-PAL-04 | `ctrl+p`, `escape` | Nothing ran; focus back on `#input` |
| P-PAL-05 | Seed 3 sessions; open palette, type a title fragment | Matching `Switch to session:` hit runs and restores that transcript (AC-48/63) |
| P-PAL-06 | During approval modal, press `ctrl+p` | Palette does not open; Deny still focused (AC-61) |

---

## 6. Session picker / switcher

### 6.1 Purpose & satisfies

FR-23/AC-48: list saved sessions by recency with title, model, message count; selecting replaces the active session (one active at a time, D15) and restores its transcript with full context; unselected sessions remain on disk only. AC-49: rename + delete (confirm required). AC-50 surfaces here for unloadable sessions (§9).

### 6.2 Layout @80×24

Full screen (not a modal): the picker is a destination (§7 flow has it as "Home"), and rename needs an inline editor. Rows: title 2 · filter 0 hidden/3 shown · table `1fr` · detail 2 · buttons 3 · footer 1 → table viewport **16 rows** (header + 15 sessions) with filter hidden, **13** with filter shown.

```
Hernnessy — sessions                                                              2 rows: title bar
┌ Title (28) ──────────────┬ Model (20) ───────┬ Msgs ┬ Updated ┐
│ ● fix parser             │ openai/gpt-x      │  42  │ 2h ago  │   ● = active session
│   add tests for lexer    │ openrouter/auto   │  17  │ 1d ago  │
│   …scrolls…              │                   │      │         │
└──────────────────────────┘                   │      │         │
selected: fix parser · openai/gpt-x · 42 messages · updated 2h ago · schema v3   detail (2 rows)
[ New (n) ]  [ Rename (r) ]  [ Delete (d) ]                                       buttons (3 rows)
^S close · / filter · enter switch · n new · r rename · d delete                 Footer
```

**Column budget @80 (borders incl.):** Title 30 · Model 22 · Msgs 8 (right-aligned) · Updated 14 = 74 + separators/padding 6 = 80. Title cell truncates with `…` (prefix `● ` 2 cells for the active row, counted in the 30). Model `truncate`. Updated is relative text (`2h ago`) or `YYYY-MM-DD` when older — computed at load (build detail; relative rendering is presentation, not stored data).

**Larger sizes:** table `1fr` absorbs rows; columns widen Title first, then Model (Msgs/Updated fixed) — extra width never breaks the 80-col layout (AC-53).

### 6.3 Widget tree

```
Screen#screen-picker
├─ Static#picker-title            "Hernnessy — sessions" (+ count in detail line, not here)
├─ Input#picker-filter            hidden until `/`; shown height 3 (border incl.)
├─ DataTable#session-table        cursor_type="row"; columns Title|Model|Msgs|Updated
├─ Static#picker-detail           selected session meta / load-error line (2 rows, wraps)
├─ Input#picker-rename            hidden unless renaming; height 3, prefilled title
├─ Horizontal#picker-actions
│   ├─ Button#btn-new-session     "New (n)"
│   ├─ Button#btn-rename          "Rename (r)"
│   └─ Button#btn-delete-session  "Delete (d)"
└─ Footer#footer                  picker bindings
```

`DataTable` chosen over hand-composed `OptionList` lines: real columns at variable width, native row cursor + `RowSelected`, thousands of sessions stay virtualized (skill reference: DataTable handles thousands of rows). Build confirms the 8.2.8 DataTable API (§11).

### 6.4 Behavior & keys

| Key | Action | Scope |
|---|---|---|
| `up`/`down` (also `j`/`k`) | Move row cursor; `#picker-detail` follows | Table focused (initial focus) |
| `enter` | Switch to cursor session → close picker → chat restored, focus `#input` | Table focused |
| `/` | Show filter input, focus it | Table focused (types nothing else while focused) |
| *(typing in filter)* | Live-filters rows by title substring (case-insensitive); cursor → first match | Filter focused |
| `esc` (filter) | Clear filter, hide input, focus table | Filter focused |
| `n` | New session → close picker → chat empty state | Table focused (never while filter focused) |
| `r` | Rename: rename input appears prefilled, focused; `enter` commits (empty/whitespace = inline detail error `title must not be empty`, stay editing), `esc` cancels editing → table focus | Table focused |
| `d` | Delete cursor session → §8.2 confirm (`Delete '<title>'? …` Cancel focused) → row removed, detail refreshes, focus table | Table focused |
| `tab`/`shift+tab` | Cycle table → filter(if shown) → rename(if shown) → New → Rename → Delete → table | Picker |
| `esc` (table) | Close picker → chat, focus `#input` (draft preserved) | Table/buttons focused |

Deleting the **active** session is allowed after its confirm (wording adds `This session is currently open; it will be closed.`); on confirm the chat behind resets to the empty-session state. (Decided OQ19, §10.) Switching while a turn is active or approval pending is unreachable: picker itself is blocked then (§5.3/OQ6), so no mid-turn switch path exists.

### 6.5 States

| State | Surface |
|---|---|
| empty (no sessions on disk) | Table replaced by centered block: `No sessions yet` + `Press n for a new session, or esc to go back.` Buttons New remains. (Sketch variant; table hidden) |
| filter-no-match | Table empty + detail line: `No sessions match "<query>". esc clears the filter.` |
| loading | `LoadingIndicator` over table area until rows mount; footer `loading sessions…` |
| error row (newer schema / corrupt) | Row still listed, title suffixed ` !` ; selecting it fills detail: `! ERROR cannot open: schema v9 is newer than supported v3 (file untouched)`; Enter shows same as chat banner notice and stays in picker (AC-50 fail-safe). Older schema: opens normally, chat gets migration notice (AC-50) |
| complete | Row cursor + detail in sync after every key; rename updates Title cell in place |

### 6.6 TCSS draft

```css
#session-table { height: 1fr; }
#picker-filter, #picker-rename { height: 3; border: tall $border; margin: 0 1; }
#picker-filter:focus, #picker-rename:focus { border: tall $accent; }
#picker-detail { height: 2; padding: 0 1; text-style: dim; }
#picker-actions { height: 3; padding: 0 1; }
#picker-actions Button { margin-right: 1; }
```

### 6.7 Accessibility notes

Row cursor is reverse-video + detail line always names the selected session in words (never position-only). All picker actions have both button stops and direct keys; letters are inert while the filter has focus so typing a title containing `n`/`r`/`d` cannot trigger them.

### 6.8 Pilot scenarios — picker

| ID | Scenario | Asserts |
|---|---|---|
| P-PICK-01 | Seed 3 sessions (varied recency); `ctrl+s` | Rows in recency order with model + count columns; active row marked `●`; focus on table |
| P-PICK-02 | `down`, `enter` | Picker closes; chat transcript = that session's messages; focus `#input` (AC-48) |
| P-PICK-03 | `/`, type fragment, `down`, `esc`, `esc` | Filter narrows live; Esc clears+refocuses table; Esc closes to chat (draft in chat input preserved) |
| P-PICK-04 | `r`, edit title, `enter`; repeat with `esc` | Title cell updates on commit; unchanged on cancel; empty title rejected inline (AC-49) |
| P-PICK-05 | `d` on a session | Confirm modal, Cancel focused; activate Cancel → row intact; repeat + confirm → row gone (AC-49) |
| P-PICK-06 | Empty data dir; open picker | `No sessions yet` block; `n` creates and lands in empty chat |
| P-PICK-07 | Filter matching nothing | §6.5 no-match detail line; table empty; Esc recovers |
| P-PICK-08 | Seed newer-schema session; select + `enter` | Detail error text; still in picker; file on disk untouched (fake FS assert) (AC-50) |

---

## 7. Settings screen

### 7.1 Purpose & satisfies

One screen for FR-6 (profiles/models), FR-33 (effective config), FR-34 (provider/tool/permission settings), FR-35 (subagent definitions), §8 Settings fields. Satisfies AC-15 (switch profile/model; footer reflects), AC-37 (rules listed + deletable), AC-41 (invalid definitions reported), AC-65 (precedence + effective config viewable), AC-67 (profile fields; **key never in config or any field**), AC-68 (tool enable/limits/workspace; rule sources shown), AC-69 (reload definitions).

**Explicit non-fields:** no token/cost/counter anywhere (D14); no API-key value input (env var **name** only, AC-67); **no scheduling/automation fields** — the approved v1 scope (§4) contains no scheduler, so there is nothing to toggle (decided OQ17, §10); no compaction settings (D8).

### 7.2 Layout @80×24

Full screen replacing chat. Rows: title 2 · tab bar 1 · pane `1fr` (19) · status 1 · footer 1 = 24. Each pane is a `VerticalScroll` form; fields are Label (23 cells) + control (remaining ~55 cells) rows, 1 row per field (+1 gap every group).

```
Hernnessy — settings                                                             title (2)
Provider | Tools | Permissions | Subagents | General                              tab bar (1)
Profile      [ openai ▾            ]  [New] [Delete]                                pane (19 rows,
Base URL     [ https://api.…       ]                                             scrollable form)
Model        [ gpt-x               ]
API key env  [ OPENAI_API_KEY      ]  env: set ✓                                  ← status is text, not value
Timeout (s)  [ 120                 ]
Retries      [ 3                   ]
Context limit[                       ]  blank = provider default                  pane scrolls ↓
…
status line: no changes / validation error / saved ✓                               status (1)
ctrl+s save · esc close (asks if unsaved)                                          Footer (1)
```

**Larger sizes:** pane absorbs rows (more form visible before scrolling); field columns keep Label 23 / control rest-of-width — labels never wrap at ≥80.

### 7.3 Widget tree & fields

```
Screen#screen-settings
├─ Static#settings-title
├─ TabbedContent#settings-tabs
│  ├─ TabPane#tab-provider
│  │   ├─ Select#set-provider-profile      (+ Button#btn-new-profile, #btn-delete-profile)
│  │   ├─ Input#set-base-url            Input#set-model
│  │   ├─ Input#set-api-key-env         Static#set-api-key-status  ("env: set" | "env: MISSING")
│  │   ├─ Input#set-timeout             Input#set-retries          Input#set-context-limit (blank ok)
│  │   └─ Static#set-provider-note      ("key is read from the environment, never stored here")
│  ├─ TabPane#tab-tools
│  │   ├─ Switch#tool-read_file / #tool-write_file / #tool-edit_file / #tool-shell / #tool-list_dir / #tool-glob   (fixed D7 set, one per tool)
│  │   ├─ Input#set-output-limit        (value as stored; unit label per config — OQ)
│  │   └─ Input#set-workspace-root      (applies to next new session; note line says so — OQ8)
│  ├─ TabPane#tab-permissions
│  │   ├─ DataTable#rules-table         columns: Effect | Action | Resource | Scope | Source
│  │   ├─ Button#btn-delete-rule        (enabled only for source=remembered rows)
│  │   └─ Static#rules-note             "last matching rule wins · config rules are read-only here"
│  ├─ TabPane#tab-subagents
│  │   ├─ DataTable#agents-table        columns: Name | Model override | Tools | Status
│  │   ├─ Static#agents-errors          invalid definition files + reasons (AC-41)
│  │   ├─ Input#set-subagent-concurrency   Input#set-subagent-max-iterations   (current config values; no invented defaults, §11 Q5)
│  │   └─ Button#btn-reload-agents
│  └─ TabPane#tab-general
│      ├─ Input#set-data-dir            Static#set-config-paths (global + project paths, read-only)
│      ├─ Select#set-theme              (registered themes incl. high-contrast — OQ12)
│      ├─ Switch#set-reduce-motion      Switch#set-debug-default
│      └─ VerticalScroll#effective-config > Static#effective-config-text  (key = value [project|global|default], read-only, AC-65)
├─ Static#settings-status             validation / save result line (1 row, wraps to 2 max)
└─ Footer#footer
```

Field notes: numeric fields (`timeout`, `retries`, `context-limit`, `output-limit`, subagent numbers) validate as integers (Textual `Input` type/validators — build-confirm §11; invalid → `-invalid` class + status line `! <field>: expected an integer (got "abc")`, Save blocked, mirroring AC-66's fix-it language). API-key status is derived at tab-open and after any env-name edit: `env: set` / `env: MISSING — requests will fail until exported` (word + state, never the value, AC-14/67). Switching the profile Select **loads that profile into the form** (staged edits to the previous profile are discarded after the same dirty-confirm as Esc, §7.4 — one rule: leaving dirty state always asks).

### 7.4 Saving, keys, focus

| Key | Action | Scope |
|---|---|---|
| `ctrl+s` | **Save form** (screen-scoped override of chat's picker binding) | Settings screen |
| `tab`/`shift+tab` | Cycle fields/buttons in DOM order within the active pane | Settings |
| `left`/`right` | Switch tab | Tab bar focused |
| `enter` | Activate focused button/switch/select (field-native behavior) | Settings |
| `esc` (clean) | Close → chat, focus `#input` | Settings |
| `esc` (dirty) | §8.2 confirm `Discard unsaved changes?` (Cancel focused) | Settings |

Save persists TOML (data layer, precedence project > global > defaults, AC-65) and then: footer model refreshes on return to chat (AC-15), theme applies immediately (`app.theme`, including high-contrast choice), reduce-motion/debug-default apply immediately, workspace-root change applies to the **next new session** (note line in Tools pane; active session workspace never silently moves — OQ8). `Delete profile` and `Delete rule` go through §8.2 confirms. Focus return: `#input`. Tab order per pane is the widget order listed in §7.3 top-to-bottom; tab bar is first stop on entry, and returning to Settings reopens on the **Provider** tab (deterministic; palette "Settings" always lands there).

### 7.5 States

| State | Surface |
|---|---|
| loading | Pane shows `LoadingIndicator` until effective config loads (usually instant; state exists for slow disks/tests) |
| validation error | Field `-invalid` + `#settings-status` names key + expected type; Save no-op (AC-66 language) |
| missing env key | `#set-api-key-status` = `env: MISSING …` (typing in the env-name field re-derives it live) |
| saved | Status `saved ✓` (word + glyph); dirty flag cleared |
| error (config write fails) | Status `! ERROR could not save: <redacted reason>`; form stays dirty/editable (no silent loss) |
| empty (no profiles) | Provider pane fields disabled except New; note `No provider profile yet — create one to send messages.`; chat banner §9 mirrors this |
| rules empty | Table header + detail line `No rules — defaults apply (reads auto-allowed; writes/shell ask).` (AC-32) |

### 7.6 TCSS draft

```css
#settings-tabs { height: 1fr; }
TabPane VerticalScroll { padding: 0 1; }   /* class-scope if subclass bleed appears (§0 rule 4) */
.field-label { width: 23; }
Input.-invalid, Select.-invalid { border: tall $error; }
#settings-status { height: 1; padding: 0 1; text-style: bold; }
#effective-config { height: 8; border: tall $border; }
```

### 7.7 Accessibility notes

Every field has a text label (never placeholder-only labeling); invalid state = error border **plus** status-line sentence; theme Select includes the high-contrast option as a named row (NFR-11). Switches are single-key toggles when focused (Space/Enter per Textual), reachable in Tab order — no mouse-only control.

### 7.8 Pilot scenarios — settings

| ID | Scenario | Asserts |
|---|---|---|
| P-SET-01 | Palette → Settings; `right` ×2 on tab bar | Tabs switch Provider→Tools→Permissions; fields focusable by Tab in listed order |
| P-SET-02 | Set timeout to `abc`, `ctrl+s` | Save blocked; status names `timeout` + expected integer; field has `-invalid` (AC-66) |
| P-SET-03 | Change model, save, `esc` to chat | Footer model = new model (AC-15/59) |
| P-SET-04 | Env var unset; open Provider tab | `#set-api-key-status` reads MISSING; **no** widget in the tree holds a key-like value field (assert tree scan) (AC-67) |
| P-SET-05 | Edit a field, `esc` | Discard confirm, Cancel focused; Cancel → still dirty in form; confirm-discard → back in chat unchanged |
| P-SET-06 | General tab: pick high-contrast theme, toggle reduce-motion, save | `app.theme` switched; chat spinner glyph becomes static `…` (§3.11 P-CHAT-05 variant) (NFR-11) |
| P-SET-07 | Permissions: select remembered rule, Delete → confirm; select config rule | Remembered rule gone after confirm; config rule's Delete disabled with note (AC-37/68) |
| P-SET-08 | Seed project overriding global `model` | `#effective-config-text` shows project value tagged `[project]` (AC-65) |
| P-SET-09 | In Settings press `ctrl+s` with valid form | Saves (does **not** open picker) — scope-override assert |

---

## 8. Help overlay & confirm modal

### 8.1 Help overlay (`?`) — purpose

Discoverability surface (TF2): every binding from §1.5 + per-screen tables, grouped by scope, since the footer can only show a subset at 80 cells. Satisfies §7 draft `?`; no FR/AC number (requirements §5.7 omits it — recorded here so QA doesn't hunt for one).

Layout: `ModalScreen` dialog 64×18 clamped like §4, title `Keybindings — Hernnessy`, one scrollable `Static` of grouped lines (Global / Chat / Approval / Picker / Settings / Palette), hint `PgUp/PgDn scroll · Esc close`. Opens from chat (transcript focus for `?`, `#input` focus via palette), initial focus = help scroll container; Esc closes → focus returns to the exact pre-help widget. At 80×24 the dialog leaves chat strips visible (same clamping as §4).

### 8.2 Confirm modal (shared pattern) — purpose

One reusable confirm for: quit-while-running (§7 draft), terminate-running-tool (AC-7), delete session (AC-49), discard settings edits (§7.4), delete profile/rule (§7). Tree: `ModalScreen` > `Vertical#confirm-dialog` > `Static#confirm-title`, `Static#confirm-message` (wraps ≤3 rows), `Horizontal` buttons `Button#confirm-cancel` (safe label — `Cancel`/`Stay`/`Keep running`, **initial focus**) + `Button#confirm-accept` (action label — `Quit anyway`/`Terminate tool`/`Delete`/`Discard`, destructive token + word). Keys: Tab/←→ cycle the two buttons (+ nothing else — focus trapped), Enter activates, **Esc = Cancel** (§1.4). Dialog size: width 90% max 56, height auto (7–10 rows) centered.

### 8.3 Widget trees & TCSS (both)

```
ModalScreen#modal-help                ModalScreen#modal-confirm
└─ Vertical#help-dialog               └─ Vertical#confirm-dialog
   ├─ Static#help-title                  ├─ Static#confirm-title
   ├─ VerticalScroll#help-body           ├─ Static#confirm-message
   │   └─ Static#help-text               └─ Horizontal#confirm-buttons
   └─ Static#help-hint                       ├─ Button#confirm-cancel  (focused first)
                                           └─ Button#confirm-accept
```

```css
#help-dialog, #confirm-dialog { border: tall $accent; padding: 0 1; background: $surface; }
#help-dialog { width: 90%; max-width: 64; height: 85%; max-height: 18; }
#confirm-dialog { width: 90%; max-width: 56; height: auto; }
#confirm-accept.-danger { color: $error; text-style: bold; }
```

### 8.4 States & accessibility

Help: loading n/a (static text built at mount); scroll position resets to top on each open (deterministic). Confirm: Esc path and initial focus both land on the safe action, so `Esc, Enter` can never destroy (delete reachable only wittingly). Quit-confirm copy: title `Quit while a turn is running?`, message `The turn will be cancelled and the session saved as-is.`, buttons `Stay` / `Quit anyway`.

### 8.5 Pilot scenarios — help/confirm

| ID | Scenario | Asserts |
|---|---|---|
| P-HLP-01 | Focus transcript, press `?`, then `esc` | Help open, grouped headings present; Esc → focus back on `#transcript` |
| P-HLP-02 | Focus `#input`, type `?` | `?` character inserted; no overlay (scoping assert) |
| P-CNF-01 | Streaming turn; focus transcript; `q` | Confirm `Quit while a turn is running?`, `Stay` focused; `esc` → chat, turn still streaming; repeat + activate `Quit anyway` → app exits (pilot sees exit) |
| P-CNF-02 | Idle; transcript focus; `q` | Exits immediately, no confirm (§7 "with confirm while a turn runs") |
| P-CNF-03 | Input focused; type `q` | Prompt text contains `q`; app alive (scoping assert) |

---

## 9. Empty / error / loading / too-small catalogue (copy is binding)

Every string below is exact UI copy (slots in `<…>`). All error surfaces use `!` + the word `ERROR` + token color (never color alone, §1.2).

| # | State | Where | Exact copy / rule | FR/AC |
|---|---|---|---|---|
| E1 | Terminal too small (<80×24) | Whole app | `Terminal too small` / `Hernnessy needs at least 80×24. Current size: <W>×<H>. Resize the terminal to continue.` — only widget visible | NFR-9, §1.1 |
| E2 | Invalid config (pre-TUI) | Process exit before TUI | stderr: `Hernnessy: invalid config in <file>: <key>: expected <type> (got <value>). Fix it and restart.` Exit ≠ 0, **no TUI launched** (AC-66 "refuses to start") | AC-66 |
| E3 | Missing API key | `#chat-banner` + status `error` | `! Missing API key — environment variable <ENV> is not set. Export it and restart Hernnessy, or set api_key_env in Settings (ctrl+p → Settings). Sending is disabled.` Enter in input re-points status detail to banner | AC-14 |
| E4 | No provider profile | `#chat-banner` | `! No provider profile configured. Open Settings (ctrl+p → Settings) to create one. Sending is disabled.` | FR-6 surface |
| E5 | Empty session | Transcript notice | §3.9 copy | FR-26 |
| E6 | No sessions (picker) | Picker §6.5 | `No sessions yet` + `Press n for a new session, or esc to go back.` | AC-48 |
| E7 | Filter no match | Picker detail | `No sessions match "<query>". esc clears the filter.` | §6.5 |
| E8 | Newer-schema session | Picker detail + row `!` | `! ERROR cannot open "<title>": schema v<X> is newer than supported v<Y>. The file was not modified.` | AC-50 |
| E9 | Older-schema session opened | Chat notice | `Session migrated from schema v<X> (original backed up).` | AC-50 |
| E10 | Stream error mid-way | Block `(error)` + error block | Partial text kept; `! ERROR <status?> <redacted provider message>` | AC-5, AC-16 |
| E11 | Non-retryable API error | Error block | Message names the fix (config key / env var), e.g. `! ERROR 401 · invalid API key — check <ENV> in your environment.` No retry attempted | AC-11 |
| E12 | Retryable error, retries exhausted | Error block + notice | `! ERROR <status> after <n> attempts (retrying exhausted).` Attempts were in status/debug meanwhile | AC-10 |
| E13 | Timeout | As E12 with `timeout` wording | `! ERROR request timed out after <t>s.` (subject to retry policy) | AC-17 |
| E14 | Context limit | Error block | `! Context limit reached — this conversation exceeds the configured context budget and no request was sent. Start a new session (ctrl+s, then n) or remove messages.` No truncation occurs | AC-12 |
| E15 | Max iterations | Notice block | `! Stopped — max iterations reached (<n>). No further model calls were made.` | AC-9 |
| E16 | Aborted stream | Block label | `assistant (aborted)` (§3.3.1) | AC-6 |
| E17 | Tool interrupted | Block status | `interrupted` (never `done`) | AC-7 |
| E18 | Unknown tool / invalid args | Tool block `error` + result text | Session does not crash; error returned to model | AC-19 |
| E19 | Invalid subagent definitions | Chat notice + Settings→Subagents rows | Chat: `! <n> agent definition(s) skipped — see Settings → Subagents.` Rows: `<file>: <reason>` | AC-41 |
| E20 | Session loading | Transcript `LoadingIndicator` | §3.9 loading state | — |
| E21 | Export done | Chat notice | `Exported Markdown to <path>.` / `Exported JSONL to <path>.` | AC-51 |
| E22 | Settings save failure | `#settings-status` | `! ERROR could not save: <redacted reason>. Your edits are still here.` | §7.5 |

Pilot coverage for E1/E3/E8/E14/E15 is P-CHAT-15, §3.5 banner assert (add to P-CHAT-01 variant with env unset), P-PICK-08, P-CHAT-13, and a fake-provider max-iterations run asserting E15 + no further requests (AC-9).

---

## 10. Decision record — former open questions (resolved 2026-12-07)

All 19 questions below were decided by the user on **2026-12-07**: 18 confirm the choices this spec had proposed; **OQ3 is the single override**. Sections §§1–9 and §11 have been swept to match (no operative text contradicts this record). Two items (OQ12 theme inventory, OQ16 `NO_COLOR`) remain *build checks* against the installed Textual (§11.1) — they are implementation verifications under a resolved decision, not open design questions. Items from requirements §11 (data-dir default, `permissions.toml` name/format, subagent limit defaults, retention, screen-reader promise) remain BA-owned and are only referenced where the UI displays them; they are not decided here.

| ID | Question | Decision (2026-12-07) | Status |
|---|---|---|---|
| OQ1 | Startup target: picker (§7 "Home") or most-recent session? | **Resume most-recent session**; empty chat if none. Picker via `ctrl+s`/palette (§2, §3) | Resolved — confirmed |
| OQ2 | `ctrl+s` for picker risks XON/XOFF on some terminals (§7 draft) | **Keep `ctrl+s`**; palette "Switch session…" is the **guaranteed fallback path** (§1.5, §5) | Resolved — confirmed |
| OQ3 | Which key inserts a newline (AC-57 alternative-key slot)? | **OVERRIDE — `ctrl+enter`, NOT the previously drafted alternative key.** Every operative mention updated (§1.5, §3.4, §3.9 copy, P-CHAT-03, §11.1). Verification caveat transfers: `ctrl+enter` delivery is terminal-dependent (kitty protocol vs plain Enter may be indistinguishable) — build verifies via `textual keys` + P-CHAT-03; if a target terminal cannot deliver a distinguishable `ctrl+enter`, build **escalates back as a design decision** and must not improvise a different key | **Resolved — OVERRIDE (the 1 of 19)** |
| OQ4 | `ctrl+c` binding / Textual 8.2.8 default? | **Unbound by design; Esc is the documented cancel.** Build confirms the 8.2.8 default cannot bypass the §8.2 mid-turn confirm (§1.5) | Resolved — confirmed (build check §11.1) |
| OQ5 | Sending while a turn runs: block vs queue? | **Blocked**; typed text preserved, status hint shown (§3.4) | Resolved — confirmed |
| OQ6 | Switch/new session mid-turn or during approval: blocked vs deferred? | **Blocked everywhere**, including palette hits; approval modal traps focus (§4, §5.3) | Resolved — confirmed |
| OQ7 | Provider-profile CRUD depth in Settings? | **Minimal**: select + edit + New (blank form) + Delete-with-confirm (§7) | Resolved — confirmed |
| OQ8 | `workspace_root` edit timing? | Saved to config; **applies from next new session**; note line in Tools pane (§7.3/§7.4) | Resolved — confirmed |
| OQ9 | Config-sourced permission rules deletable from UI? | **Read-only in UI**; only `remembered` rules deletable (§7, AC-37) | Resolved — confirmed |
| OQ10 | Export destination/overwrite? | **`<data_dir>/exports/<id>.md|.jsonl`**, overwrite same id+format (§5.3, AC-51) | Resolved — confirmed |
| OQ11 | Missing-key/no-provider: in-TUI banner vs pre-TUI exit (E2)? | **In-TUI banner, sending disabled** — recoverable via Settings env-var name; an actual env export still needs a restart. NOT a pre-TUI exit (§9 E3/E4) | Resolved — confirmed |
| OQ12 | High-contrast theme: exact registered theme name(s) in 8.2.8? | Settings theme Select lists registered themes with **≥1 high-contrast entry required** (NFR-11); exact names via build inventory of 8.2.8 (may need a Hernnessy-registered theme) — build check, §11.1 | Resolved — confirmed (build check) |
| OQ13 | Approvals raised by a subagent: surfaced how? | **Immediate modal in parent UI**, labelled `requested by subagent <name>` (§4.2) | Resolved — confirmed |
| OQ14 | Editable keybindings in Settings? (§8 `keybindings?`) | **Read-only in v1**; Help overlay (§8.1) is the reference | Resolved — confirmed |
| OQ15 | Parent brief's "session size" in Settings? | Maps to existing fields: provider `context_limit` (AC-12), tool output limit (AC-29), max iterations (AC-9) — §7.3 | Resolved — confirmed |
| OQ16 | Does Textual 8.2.8 honor `NO_COLOR`? | **Build confirms** 8.2.8 behavior (§11.1); design stays legible regardless (§1.2) | Resolved — confirmed (build check) |
| OQ17 | "Scheduling on/off" settings? | **None** — no scheduling fields exist in approved v1 scope (§4, §7.1) | Resolved — confirmed |
| OQ18 | Reduced-motion default + env auto-detect? | **Default off; manual Settings toggle only** — no env auto-detection (§1.2, §7) | Resolved — confirmed |
| OQ19 | Delete active session from picker? | **Allowed with explicit confirm**; chat resets to empty session (§6.4) | Resolved — confirmed |

---

## 11. Hand-off to build & QA

### 11.1 Build must confirm against installed Textual 8.2.8 (exact commands)

Run in repo root (no source edits needed for any of these; they read the installed environment):

```sh
.venv/bin/uv run python -c "import importlib.metadata as m; print(m.version('textual'))"          # expect 8.2.8
.venv/bin/uv run python -c "from textual.widgets import Markdown; print(hasattr(Markdown,'get_stream'))"  # §3.3.1 streaming path; False → append() batched ≤10/s
.venv/bin/uv run python -c "from textual.widgets import Static; print(hasattr(Static,'content'))"          # expect True (6.0 rename); absent → build pins older API deliberately
.venv/bin/uv run python -c "from textual.widgets import Select; print(Select.NULL)"                        # 8.0 rename (§7 theme/profile selects)
.venv/bin/uv run textual keys                                                                            # press ctrl+enter, ctrl+s, ctrl+d: record delivered key names (decisions OQ3 override, OQ2)
.venv/bin/uv run python -c "from textual.app import App; print([t for t in App().theme] if False else 'check theme registry in app')"  # inventory themes for decision OQ12 build check (§7.2)
```

Confirm specifically (from §1.7 "Reference" row): `ModalScreen`+`push_screen_wait` inside `@work`; `Footer` binding subset behavior; `Static.content`; `Select.NULL`; `DataTable` `cursor_type="row"` + row-selected message; `Collapsible` focus exclusion mechanism; side borders (`border-top`/`border-bottom`) + `min-height` in TCSS; `Input` integer validation/`-invalid` classes; theme variable names (`$border` etc.); RichLog focusability for the drawer Tab stop; palette focus restoration; Textual key names for pilot (`pageup`, `shift+tab`, `ctrl+enter`).

Manual checks (need a real terminal — the designer has no shell/render, so these are named, not claimed done): `textual run --dev <entrypoint>` hot-reload pass at 80×24; `ctrl+s` under a flow-control terminal (decision OQ2 — palette remains the guaranteed fallback); high-contrast theme legibility on a light terminal background (decision OQ12); NO_COLOR run (decision OQ16 build check).

### 11.2 QA hand-off

- **Pilot scenarios:** P-CHAT-01…15 (§3.11), P-APR-01…07 (§4.8), P-PAL-01…06 (§5.7), P-PICK-01…08 (§6.8), P-SET-01…09 (§7.8), P-HLP-01…02 + P-CNF-01…03 (§8.5), plus §9 items (E1 via P-CHAT-15, E3 banner variant, E15 max-iterations). All at `size=(80, 24)` via `app.run_test(...)` + `pilot.pause()` before asserts; assert `.content` substrings and focused-widget identity, never spinner frames.
- `pytest-textual-snapshot` is **not** in the installed test group (`pytest`, `pytest-cov` only, `pyproject.toml`) — do not spec snapshot tests until build adds the plugin; Pilot assertions above are the v1 contract.
- Build/QA run: `.venv/bin/uv run --all-groups pytest -q` (per `AGENTS.md` verify order: ruff → ruff format --check → ty → pytest).
- Traceability: §2 table maps every FR-26…32 AC to its screen; QA traces AC-52…64 to the P-* IDs above.

### 11.3 Key design decisions (summary for the report)

1. **Chat chrome = 10 fixed rows** (title 2 / input 5 / status 2 / footer 1); transcript is the sole flexible zone → 14 rows @24, wrapping always (AC-52/53).
2. **Esc ladder + text-input scoping** resolve §7's draft `q`/`?`/`Esc` into a trap-free model (§1.4–1.5): single letters type in inputs, act outside them.
3. **D17 placeholder lives in the footer** (`calling <tool>…`), zero transcript footprint until args complete — partial JSON has nowhere to leak (AC-60).
4. **Builtin Textual palette** (`ctrl+p`, verified) + one custom provider; inventory in §5.3 is binding, mechanism flexible.
5. **Session picker as a screen with `DataTable`** (real columns, virtualized), `/` filter, inline rename, confirm-delete.
6. **Settings = staged form, `ctrl+s` save (screen-scoped), dirty-confirm on Esc**; env-var-name-only for keys (AC-67); effective-config readout (AC-65).
7. **Debug drawer docks in-place (8 rows)** without stealing focus; redaction upstream of the widget.
8. **One confirm modal** for quit/tool-cancel/delete/discard with safe-option focus + Esc=cancel everywhere.
9. **16-color token design with text-word state signals**; high-contrast theme + reduce-motion toggle as first-class settings (NFR-11).
