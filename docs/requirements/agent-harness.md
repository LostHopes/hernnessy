# Hernnessy — Requirements

- **Status:** APPROVED v1.0, 2026-12-07 — blocking decisions resolved in §1 (D1–D17); the §11 non-blocking defaults were accepted as proposed at approval.
- **Owner:** Business Analyst (subagent), for the main agent / user.
- **Last updated:** 2026-12-07
- **Supersedes:** `docs/requirements/learning-harness.md` (discarded premise; removed at approval).

> Nothing here is a client-confirmed fact beyond the user decisions in §1. Items marked **Assumption** are working guesses; anything still undecided is listed in §11.

---

## 1. Context & problem

`build-harness` is a personal exercise: build **Hernnessy**, a **coding agent harness** in Python + Textual. The harness is the layer around the model — the agent loop, tools, sessions, permissions and subagents — not a product or LMS on top of it. "It must be just a harness."

The repo currently has no product code, package layout or entrypoint; Textual is the only runtime dependency (`pyproject.toml`). The existing `.opencode/agents/*.md` files are format prior art only; Hernnessy does not import them (D10, see §9).

**User decisions for v1:**

| # | Decision |
|---|---|
| D1 | **Scope:** full agent harness from day one — tools, subagents, session management, permission gates. |
| D2 | **Model backend:** OpenAI-compatible API behind one client interface (works with OpenAI, OpenRouter, local servers, etc.). |
| D3 | **TUI:** chat transcript + input + status/keybinding footer, keyboard-first (Textual). |
| D4 | **State & safety:** sessions persisted locally; approval gates before tool actions (shell, file edits). |
| D5 | **Permissions:** safe-by-default — reads inside the workspace are auto-allowed; writes and shell require approval or a remembered rule. Rule precedence is **last match wins**. "Always allow" is remembered **per project** (not global, not per-session). There is **no approval timeout**; the prompt blocks until the user answers or presses `Esc`. A denial is fed back to the model, which may retry differently in the same turn. |
| D6 | **Subagents:** separate model calls with **fresh context** (child conversation = definition system prompt + delegated task). Permissions are the **intersection** with the parent's. **Depth is 1** (children cannot spawn children). The child uses the parent's model unless the definition pins a different one. The child returns its final result to the parent. |
| D7 | **Tool set (v1, fixed):** `read_file`, `write_file`/`edit_file`, `shell`, `list_dir`/`glob`, `grep`. No web fetch/search, no todo/plan tool. |
| D8 | **Context compaction:** none. When the conversation would exceed the context budget, the turn is **blocked with guidance** (fail loudly) — no truncation, summarisation or history editing. |
| D9 | **Config:** TOML. Global `~/.config/hernnessy/config.toml`, overridden by project `.hernnessy/config.toml`. Precedence: project > global > defaults. |
| D10 | **Agent definitions:** Markdown + YAML frontmatter in project-local `.hernnessy/agents/`. Same format family as this repo's `.opencode/agents/*.md`, but harness-owned files and permission semantics; OpenCode files are **not imported**. The harness is named **Hernnessy**. |
| D11 | **MCP:** explicitly out for v1. The tool registry is designed to be extensible so an MCP client can slot in later — a design constraint, not a v1 feature. |
| D12 | **Shell sandboxing:** workspace scoping only. No OS sandbox, no containers in v1; approval gates are the control. |
| D13 | **Persistence:** one JSON file per session in a data directory; writes are atomic (temp file + rename); a schema version field is required. |
| D14 | **Token/cost tracking:** none in v1. Usage is not recorded or displayed. |
| D15 | **Multi-session UI:** one active session at a time; switch via the session picker or command palette; inactive sessions persist on disk only. |
| D16 | **Platforms:** Linux only for v1. macOS likely works via Textual but is untested (no promise). |
| D17 | **Streaming tool calls:** a placeholder spinner (`calling <tool>…`) while arguments stream; the complete call is rendered once finished. No raw partial-JSON display. |

## 2. Goals / non-goals

**Goals**
- A complete, understandable agent loop with streaming, tool execution, cancellation and guards.
- A safe default posture: no mutating tool runs without an explicit allow rule or approval.
- Subagent delegation with isolated context and bounded permissions.
- Sessions that survive crashes and can be resumed, browsed and exported.
- A keyboard-first TUI that stays responsive while the model streams or a tool runs.

**Non-goals (v1)**
- Being a general chat UI or a learning/LMS product.
- Multi-user, hosted or team features.
- Rich media, web UI, mobile.
- A plugin marketplace or arbitrary third-party tool ecosystem.
- Autonomous background agents running without the user present.
- Token/cost accounting (D14).
- OS-level sandboxing or containers; approvals plus workspace scoping are the v1 control (D12).

## 3. Target users

Personal use (D1). One persona:

- **P1 — Owner/developer:** a single technical user running the harness in a terminal on their own machine, driving coding tasks, reviewing approvals, and debugging the loop. They value transparency (raw traffic view), control (permissions) and speed (keyboard).

**Assumption:** there is no second persona in v1. If this changes (e.g. sharing with a team), the session store and permission model need revisiting.

## 4. Scope

**In scope (v1):** agent loop, provider layer, tool set, permission gates, subagents, sessions/persistence, TUI, config, logging/debug view.

**Out of scope (v1):** MCP client, remote/shared sessions, OS-level sandboxing or containers, multi-agent orchestration beyond parent→child, image/audio input, token/cost tracking, and non-Linux platform support (Linux only in v1).

---

## 5. Functional requirements

IDs are stable. Acceptance criteria use global `AC-n` labels so QA can trace each one to a test. All ACs are written against the decisions in §1; none depends on an unresolved blocking question.

### 5.1 Agent loop

**FR-1 Run a turn to completion.**
Send the conversation to the model, receive text and/or tool calls, execute tools, append results, and repeat until the model returns a final answer.
- AC-1: Given a session and a model that returns a final text answer, when the user sends a prompt, then the assistant text appears in the transcript and the turn ends with status `idle`.
- AC-2: Given a model response containing a tool call, when the loop executes it, then the tool result is appended to the conversation and the conversation is sent to the model again.
- AC-3: Given a turn with several tool-call rounds, then every call and its result appear in the transcript in execution order.

**FR-2 Stream output.**
- AC-4: Given a streaming response, then assistant text appears incrementally and the input/scroll controls remain responsive while streaming.
- AC-5: Given a stream that errors midway, then the partial text is kept and marked incomplete, and an error notice is shown.

**FR-3 Cancel a turn.**
- AC-6: Given streaming is in progress, when the user presses `Esc`, then no further tokens are rendered within 1 s and the message is marked `aborted`.
- AC-7: Given a tool is running, when the user cancels and confirms, then the tool is terminated and recorded as `interrupted` (never as a successful result).
- AC-8: Given an aborted turn, then the session stays usable and the next prompt starts a fresh turn.

**FR-4 Guards, retries and context.**
- AC-9: Given the configured max iterations is reached, then the loop stops with a clear message and makes no further model calls.
- AC-10: Given a retryable API error (timeout, 5xx, rate limit), then it is retried with backoff up to the configured limit, and attempts are visible in the status/log.
- AC-11: Given a non-retryable error (auth failure, invalid request), then no retry occurs and the message names what to fix (e.g. which config key or env var).
- AC-12: Given the conversation would exceed the configured context budget before a model call, then the turn stops with an explicit error and guidance (start a new session or remove messages), and no truncation, summarisation or history editing occurs.

### 5.2 Provider layer

**FR-5 OpenAI-compatible client.**
- AC-13: Given base URL, API-key env var and model name, when a turn starts, then the request goes to the configured OpenAI-compatible chat endpoint with the configured model, and the response is parsed into text and tool calls.
- AC-14: Given the API-key env var is missing or empty, then the app shows an error naming the variable and sends no request.

**FR-6 Provider profiles and model selection.**
- AC-15: Given multiple provider profiles, then the user can switch the active profile/model from the TUI (settings or command palette) and the footer reflects the active model.
- AC-16: Given a provider returns an error body, then the UI shows the status code and message with secrets redacted.

**FR-7 Timeouts.**
- AC-17: Given a request exceeds the configured timeout, then it is cancelled and reported as a timeout, subject to the retry policy.

### 5.3 Tools

**v1 tool set (fixed, D7):**

| Tool | Why it is in v1 | Risk |
|---|---|---|
| `read_file` | Cheapest way to give the model context. | Low (path escape) |
| `write_file` / `edit_file` | The harness must change code to be useful; exact-match edit avoids blind overwrites. | High → gated |
| `shell` | Tests, git, linters, builds; without it the agent is a chat bot. | Highest → gated |
| `list_dir` / `glob` | Discovery without dumping a whole tree. | Low |
| `grep` | Targeted search across a repo. | Low |

Excluded from v1 (fixed): web fetch/search, todo/plan tool, MCP tools, browser, image input. The registry stays extensible so an MCP client can be added later (D11), but no MCP functionality ships in v1.

**FR-8 Tool registry and schemas.**
The registry is designed so new tool providers (e.g. an MCP client) can be added without changing the agent loop (D11).
- AC-18: Given the v1 tool set, then each tool declares a name, description, JSON-schema input, and these declarations are exactly what is sent to the model.
- AC-19: Given the model calls an unknown tool or passes invalid arguments, then an error result is returned to the model and the session does not crash.

**FR-9 Read a file.**
- AC-20: Given a path inside the workspace, then the content is returned with line numbers, truncated to the configured limit with an explicit truncation marker.
- AC-21: Given a path outside the workspace (via `..`, absolute path or symlink escape), then the call is refused unless policy explicitly allows it, and the refusal is returned to the model.

**FR-10 Write or edit a file.**
- AC-22: Given an allowed write, then the file is replaced atomically and the result reports lines/bytes changed.
- AC-23: Given an edit whose target text does not match exactly once, then the edit is rejected with an explanatory error and the file is unchanged.

**FR-11 Run a shell command.**
- AC-24: Given a command, then it runs in the workspace directory with a timeout, and stdout/stderr/exit code are captured and truncated per limits.
- AC-25: Given a long-running command, then cancelling it terminates the process tree (no orphan processes remain).
- AC-26: Given a non-zero exit code, then the exit code and output are returned as an error result the model can react to.

**FR-12 List and search.**
- AC-27: Given a glob pattern, then matching workspace paths are returned up to a bound, with a truncation notice when exceeded.
- AC-28: Given a search pattern, then matches include path, line number and line preview, bounded and truncated.

**FR-13 Output limits.**
- AC-29: Given any tool output above the configured limit, then it is truncated deterministically and the marker states how much was omitted.

**FR-14 Workspace scoping.**
- AC-30: Given a workspace root, then all file tools resolve paths against it and refuse escapes unless a permission rule explicitly allows them.

### 5.4 Permissions & approvals

Prior art (not a decision): this repo's `.opencode/agents/*.md` use YAML frontmatter rules of the shape `action` / `resource` / `effect` (`allow` | `deny`). Hernnessy uses the same format family for its own definitions but does not import OpenCode files (D10). Rule precedence is **last match wins** (D5).

**FR-15 Evaluate a policy decision.**
- AC-31: Given an action and resource, then the effective decision (`ask` | `allow` | `deny`) is taken from the last matching rule, and the UI shows which rule produced it.
- AC-32: Given no matching rule, then reads inside the workspace are allowed, while writes and shell actions require approval; reads outside the workspace are refused by default (consistent with FR-14).

**FR-16 Approval prompt.**
- AC-33: Given a decision of `ask`, then the turn blocks with no timeout, and a modal shows the exact action (full command, or file path plus diff/content) with allow-once / always-allow / deny choices; it stays until the user answers or presses `Esc`.
- AC-34: Given the user denies (or presses `Esc`), then a refusal is appended as the tool result, the tool never executes, and the model may retry with a different action in the same turn.
- AC-35: Given "always allow", then a rule is remembered for the current project only (not globally, not just this session), and can be reviewed and revoked.

**FR-17 No silent execution.**
- AC-36: Given any tool that mutates state or runs shell, then it cannot execute without an allow rule or explicit approval, and this is enforced in the core, not only in the UI.

**FR-18 Remembered rules & permission inheritance.**
- AC-37: Given remembered rules, then the app lists them with action, resource, effect and scope (project), and they can be deleted.
- AC-38: Given a subagent, then its effective permissions are the intersection of its own rules and its parent's (a child can never gain more than the parent).

### 5.5 Subagents

**FR-19 Delegation.**
- AC-39: Given a subagent definition and a task, when the parent delegates, then the child runs as a separate model call with a fresh conversation (definition system prompt + task only), uses the parent's model unless the definition pins another, cannot delegate further (depth 1), and returns its final result to the parent as a tool result.
- AC-40: Given the child errors or hits its iteration limit, then the parent receives an error result and can continue.

**FR-20 Definitions.**
- AC-41: Given Markdown files with frontmatter in `.hernnessy/agents/`, then they are discovered and validated; invalid definitions are reported and skipped.
- AC-42: Given a definition restricts tools or permissions, then the child cannot use anything beyond that restriction.

**FR-21 Concurrency, cancellation, isolation.**
- AC-43: Given a concurrency limit, then no more than that many children run at once; excess delegations queue or are refused per config.
- AC-44: Given cancellation during a child run, then the child is cancelled and the parent is told it was cancelled.
- AC-45: Given a completed child run, then its intermediate messages are not injected into the parent transcript; only the result and metadata are.

### 5.6 Sessions & persistence

**FR-22 Session record.**
One JSON file per session in the data directory; every write is atomic (temp file + rename) and carries a schema version (D13).
- AC-46: Given a completed turn, then the session's JSON file contains messages, tool calls/results, provider/model, timestamps and a schema version.
- AC-47: Given a crash mid-write, then the temp file is discarded and the last complete session file loads unchanged (no partial record is accepted).

**FR-23 Resume and browse.**
Only one session is active at a time (D15).
- AC-48: Given saved sessions, then a picker lists them by recency with title, model and message count; selecting one replaces the active session, restores its transcript and continues with full context, while unselected sessions stay on disk only.
- AC-49: Given a session, then the user can rename and delete it (delete requires confirmation).

**FR-24 Schema versioning.**
- AC-50: Given an older schema, then it is migrated on load with a backup of the original; given an unsupported newer schema, then it fails safely with a clear message.

**FR-25 Export.**
- AC-51: Given a session, then it can be exported to Markdown (human) and JSONL (machine), with tool output included per a redaction setting.

### 5.7 TUI (Textual)

**FR-26 Layout.**
- AC-52: Given an 80×24 terminal, then transcript, input and footer are all visible and content wraps rather than being clipped horizontally.
- AC-53: Given a larger terminal, then the extra space is used without breaking the 80×24 layout rules.

**FR-27 Transcript rendering.**
- AC-54: Given assistant Markdown, then headings, lists, code blocks and inline code render; malformed Markdown renders without crashing.
- AC-55: Given a tool call, then it renders as a block with tool name, one-line summary, status, and collapsed output that can be expanded.
- AC-56: Given the user has scrolled up while output streams, then the view does not force-scroll; a "jump to latest" affordance is shown.

**FR-28 Input editor.**
- AC-57: Given the input, then multi-line text can be entered, sent with the documented key, and a newline inserted with the documented alternative key.
- AC-58: Given an empty input, pressing Up recalls previous prompts.

**FR-29 Status footer.**
- AC-59: Given activity changes, then the footer shows the current state (`idle` / `streaming` / `running tool` / `waiting approval` / `retrying`) and the active model.
- AC-60: Given a tool call whose arguments are still streaming, then the activity area shows a placeholder (`calling <tool>…`) and the transcript renders the complete call only once arguments finish; raw partial JSON is never displayed.

**FR-30 Approval modal UX.**
- AC-61: Given a pending approval, then focus is trapped in the modal, the exact action is shown, and the safest option (deny) is focused by default.
- AC-62: Given a long command or diff, then the modal scrolls so the whole action can be inspected before deciding.

**FR-31 Command palette.**
- AC-63: Given the palette shortcut, then it opens and can run primary actions (new session, switch session, switch model, settings, toggle debug, cancel turn).

**FR-32 Debug / traffic view.**
- AC-64: Given debug mode, then raw model requests/responses and tool invocations are viewable with secrets redacted.

### 5.8 Configuration

**FR-33 Load config with precedence.**
- AC-65: Given TOML config at `~/.config/hernnessy/config.toml` (global) and `.hernnessy/config.toml` (project), then project values override global values and global overrides built-in defaults, with the effective config viewable.
- AC-66: Given invalid config, then the app reports file, key and expected type and refuses to start rather than silently substituting defaults.

**FR-34 Provider, tool and permission settings.**
- AC-67: Given a provider profile, then base URL, model, timeout, retries and the API-key env-var name are configurable; the key itself is read from the environment and never written to config or session files.
- AC-68: Given tool settings, then enable/disable, output limits and workspace root are configurable; given permission rules in config, then they merge with project-remembered rules and the rules view shows each source.

**FR-35 Subagent definition loading.**
- AC-69: Given Markdown + YAML frontmatter agent definitions in `.hernnessy/agents/` (project-local, harness-owned), then they are loaded at startup and can be reloaded via a command; OpenCode agent files are not imported.

---

## 6. Non-functional requirements

Numbers marked *(proposed)* are draft targets, not agreed facts.

- **NFR-1 Responsiveness:** the UI never blocks on network or tool work; streaming text renders smoothly and the input stays usable. *(proposed: first token shown as it arrives; no frame stall > 100 ms under normal streaming.)*
- **NFR-2 Cancellation guarantees:** `Esc` stops token rendering within 1 s, terminates tool process trees, and leaves no partial tool result recorded as success. Cancellation is tested for both stream and tool phases.
- **NFR-3 Safety:** no silent mutating tool execution (FR-17); workspace path scoping with symlink/`..` resolution; approval prompts show the exact action; secrets (API keys, tokens) are redacted from logs, debug view and exports. Shell commands run with the user's OS privileges (no sandbox or containers in v1, D12); approval gates and workspace scoping are the only controls, and this limitation must be stated honestly in the docs. Relevant standard: OWASP Top 10 for LLM Applications, esp. prompt injection and excessive agency (<https://owasp.org/www-project-top-10-for-large-language-model-applications/>).
- **NFR-4 Data integrity:** session and config writes are atomic; a crash never loses the last committed turn or corrupts the store.
- **NFR-5 Privacy:** local-first; the only outbound traffic is to the configured model provider. No telemetry without explicit opt-in.
- **NFR-6 Testability:** the agent loop, tools, permission evaluation and scheduling are separable from the UI; a fake provider enables deterministic loop tests; Textual UI flows are covered with `textual.pilot` (Textual testing docs, <https://textual.textualize.io/>).
- **NFR-7 Maintainability:** Python ≥3.14, uv-managed, `ruff` + `ty` clean, pytest with coverage for domain logic *(threshold proposed: 80%)*.
- **NFR-8 Observability:** structured local logs with rotation and redaction; debug view of raw traffic; errors name the failing config key/path where possible.
- **NFR-9 Portability:** Linux only in v1 (D16). macOS will likely work through Textual but is untested and unsupported (no promise); Windows is not supported. Minimum supported size 80×24.
- **NFR-10 Scale:** a session with thousands of messages remains usable (no re-render of the whole transcript per token) *(proposed)*.
- **NFR-11 Accessibility:** keyboard-only operation; status and errors are never conveyed by colour alone; a high-contrast theme exists. Screen-reader support is an **Open question**, not a promise.

## 7. TUI screen-flow sketch

```
Home / Session picker (one active session)
 ├─ New session ──► Chat
 ├─ Switch session ──► Chat (restored transcript)
 ├─ Settings ──► provider profiles, tools, permissions, subagents, data dir, config paths
 └─ Command palette (ctrl+p) ──► any primary action

Chat (primary screen)
 ├─ transcript pane  (assistant Markdown, tool-call blocks, user prompts)
 ├─ input editor     (multi-line, history)
 └─ footer           (model · activity · key hints)

Approval modal (blocking, over Chat)
 └─ exact action (command / diff) · allow once · always allow · deny

Debug drawer (toggle) ──► raw request/response, tool traffic (redacted)
```

**Chat wireframe (80×24):**
```
┌ session title · model ─────────────────────────────────────────────┐
│ you> fix the failing test in tests/test_parser.py                   │
│                                                                    │
│ assistant: I'll look at the test first.                             │
│ ▸ read_file  tests/test_parser.py            done   (collapsed)     │
│ ▸ shell      uv run pytest -q tests/test_parser.py   running…       │
│                                                                    │
├────────────────────────────────────────────────────────────────────┤
│ > █                                                                │
├────────────────────────────────────────────────────────────────────┤
│ streaming · openai/gpt-x · esc cancel  ctrl+p palette               │
└────────────────────────────────────────────────────────────────────┘
```

**Draft keybindings:** `Enter` send · `Alt+Enter` newline · `Esc` cancel turn / close modal · `ctrl+p` palette · `ctrl+s` session picker · `ctrl+d` debug · `?` help · `q` quit (with confirm while a turn runs).

**States to design:** no provider configured, missing API key, streaming, tool running, waiting approval, retrying, aborted, context limit reached, empty session.

## 8. Data model (high level)

```
Session            id, title, workspace, provider_profile, model,
                   created_at, updated_at, schema_version, messages[]
Message            id, session_id, role (user|assistant|tool|system),
                   parts[] (text | tool_call | tool_result), created_at,
                   status (complete|streaming|aborted|error)
ToolCall           id, name, arguments (raw JSON), provider_call_id
ToolResult         call_id, output, is_error, exit_code?, truncated?,
                   duration_ms, permission_decision?
PermissionRule     action, resource, effect (allow|deny|ask), scope (project),
                   source (config|remembered|agent), created_at
SubagentDefinition name, description, prompt, tools[], permissions[],
                   model_override?, max_iterations?
ProviderConfig     name, base_url, api_key_env, model, timeout, retries,
                   context_limit?
Settings           data_dir (default `~/.local/share/hernnessy/`), config paths,
                   workspace_root, theme, debug, tool_limits, default_provider,
                   keybindings?
```

- One JSON file per session in the data directory; each write goes to a temp file and is renamed into place. Only one session is active at a time (D13, D15).
- Remembered rules are stored per project (proposed `.hernnessy/permissions.toml`) so "always allow" survives across sessions in that project; each rule records its source for the rules view.
- Schema version is mandatory; migration is one-way with a backup.

## 9. Prior art & references

| Source | What it informs | Caveat |
|---|---|---|
| `.opencode/agents/*.md` in this repo | Permission rule shape (`action`/`resource`/`effect`), subagent frontmatter (`description`, `mode`, `color`, `permissions`), Markdown body as prompt. | Format family only: Hernnessy does not import these files (D10); it uses its own `.hernnessy/agents/` definitions with last-match-wins semantics (D5). |
| `AGENTS.md` in this repo | Subagents start with fresh context and receive a task; pipeline of specialised roles. | Project convention, not a product requirement. |
| Textual docs (<https://textual.textualize.io/>) | TUI framework: screens, keybindings, widgets, testing via `pilot`. | Framework capability, not a design decision. |
| OpenAI API reference (<https://platform.openai.com/docs/api-reference/chat>) | Shape of the OpenAI-compatible chat completions request/response, including tool calls and streaming. | "OpenAI-compatible" servers vary; compatibility is an **Assumption** to test against each target provider. |
| OWASP Top 10 for LLM Applications (<https://owasp.org/www-project-top-10-for-large-language-model-applications/>) | Risks framing for prompt injection and excessive agency. | General guidance, not a certification. |

No competitor comparison is included: this is a personal exercise, not a product, so "competitors" would add noise. If the user wants it later, it can be added.

## 10. Assumptions

- **A1** Single user, single machine, local-first.
- **A2** One workspace (project directory) per session; cross-workspace work is out of scope.
- **A3** The model provider exposes an OpenAI-compatible chat API with tool calling and streaming. Providers that deviate are handled as compatibility issues, not a new architecture.
- **A4** The user supplies their own API key via environment variables.
- **A5** Terminal-first; no mouse requirement.
- **A6** Shell commands run with the user's OS privileges; there is no OS sandbox or container in v1, and approval gates plus workspace scoping are the only controls (D12).
- **A7** Agent definitions are Markdown + YAML frontmatter under `.hernnessy/agents/`, owned by Hernnessy; OpenCode files are not imported (D10).
- **A8** Session data defaults to `~/.local/share/hernnessy/` (XDG data dir). This is a proposed default, not a user decision (see §11).

## 11. Open questions (non-blocking)

All blocking questions from v0.2 are resolved in §1 (D1–D17). The items below are defaults chosen in this draft that the user may want to confirm; none blocks build.

1. **Data directory default:** `~/.local/share/hernnessy/` (XDG data dir) is proposed. Confirm, or choose a project-local `.hernnessy/data/`.
2. **Remembered-rule file:** rules are proposed to live in `.hernnessy/permissions.toml` (project-local). Confirm the file name/format.
3. **Approval `Esc` semantics:** this draft treats `Esc` as deny (the refusal is fed back to the model), not as aborting the whole turn. Confirm.
4. **Outside-workspace reads:** refused by default (consistent with FR-14). Confirm this is preferred over asking the user each time.
5. **Subagent limits:** concurrency and per-child max iterations are configurable but have no agreed defaults (proposed: concurrency 4, iterations 20).
6. **Session retention:** nothing is deleted automatically; no retention/cleanup policy is defined.
7. **Screen-reader accessibility:** support is unverified and not promised.

**Deferred as future work (explicitly not v1):** MCP client (the registry stays extensible), OS-level shell sandboxing/containers, token/cost tracking, context compaction (v1 fails loudly instead), multi-session tabs (one active session in v1), macOS/Windows support, web fetch/search, and a web UI.

## 12. Risks & dependencies

| Risk | Impact | Mitigation |
|---|---|---|
| Permission bypass via path tricks or shell | High | Central enforcement (FR-17), resolve `..`/symlinks (FR-14), tests for escape cases. |
| Prompt injection from file/tool content drives dangerous actions | High | Approval gates, least privilege, OWASP LLM guidance (NFR-3); no mutating action runs without a rule or approval. |
| Shell runs with the user's OS privileges and no sandbox | High | Approval gates show the exact command; workspace scoping (D12); document that approvals are the only control. |
| Cancellation leaves orphan processes or corrupt state | Medium | Process-tree termination (AC-25), explicit `interrupted` status (AC-7). |
| Provider incompatibility ("OpenAI-compatible" varies) | Medium | One client interface plus contract tests against each target provider (A3). |
| Context growth makes long sessions unusable | Medium | Fail-loud context guard (AC-12); starting a new session is the escape hatch. |
| Scope creep toward a full product | Medium | Non-goals (§2), "just a harness" constraint. |
| Secrets leak into logs/exports | High | Redaction in logs, debug view and export (NFR-3, AC-67). |
| Textual API churn | Low–Medium | `uv.lock` pinning; domain logic independent of UI (NFR-6). |
| No package layout/entrypoint yet | Low | Decide during build; this doc stays implementation-agnostic. |

**Dependencies:** Textual, an OpenAI-compatible provider + API key, the remaining non-blocking defaults in §11, and the repo's uv/ruff/ty/pytest toolchain.
