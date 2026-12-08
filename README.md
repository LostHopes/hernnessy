# Hernnessy

**Hernnessy** is a personal coding-agent harness: a keyboard-first terminal app
(Textual TUI) that runs an AI coding agent — streaming model output, gated file
and shell tools, permission rules, subagents, and persisted sessions — against
any OpenAI-compatible model provider. It *is* just a harness: the agent loop,
tools, permissions and sessions, no product layer on top.

- Package: `hernnessy` · Console script: `hernnessy` · `python -m hernnessy`
- Version: `0.1.0` · Platforms: **Linux** (macOS likely works via Textual but
  untested; no Windows) · Python **3.14+** · uv-managed
- Safe-by-default permissions; nothing mutating runs without an explicit allow
  rule or your approval. There is **no OS sandbox** — see [Safety](#safety).
- One OpenAI-compatible backend: OpenAI, OpenRouter, local servers, etc.
- No MCP, no web tools, no context compaction, no token/cost tracking (v1).

---

## Contents

1. [Install](#install)
2. [Configure a provider](#configure-a-provider)
3. [First run](#first-run)
4. [Using Hernnessy](#using-hernnessy)
   - [Interface](#interface)
   - [Keyboard reference](#keyboard-reference)
   - [Esc ladder](#esc-ladder)
   - [Command palette](#command-palette)
   - [Approvals & permissions](#approvals--permissions)
   - [Tools](#tools)
   - [Sessions](#sessions)
   - [Subagents](#subagents)
   - [Settings](#settings)
   - [Configuration reference](#configuration-reference)
5. [Architecture](#architecture)
6. [Safety](#safety)
7. [Troubleshooting](#troubleshooting)
8. [Development & verification](#development--verification)
9. [Known v1 limitations](#known-v1-limitations)
10. [Further reading](#further-reading)

---

## Install

### Requirements

- Linux, terminal with UTF-8; minimum size **80×24** (below that a "terminal
  too small" message is shown).
- **Python 3.14** or newer.
- **[uv](https://docs.astral.sh/uv/)** (recommended; any pip environment with
  Python 3.14 works too).
- An API key for an **OpenAI-compatible** provider, exported in your
  environment. The key itself is read from an environment variable; it is
  **never** written to config or session files. Only the *name* of the
  variable is configured.
- The provider must support streamed (SSE) `/chat/completions` with tool
  calling.

### From source (recommended)

Hernnessy is not published to a package index; install from the repository.

```sh
git clone <repository-url> hernnessy
cd hernnessy

# Runtime-only environment:
uv sync                 # or: uv sync --frozen
# Full environment (lint/test/type-check + dev tools):
uv sync --all-groups

uv run hernnessy
```

Without uv, using pip in an activated Python 3.14 virtualenv:

```sh
pip install .
hernnessy          # or: python -m hernnessy
```

The package installs a `hernnessy` console script pointing at
`hernnessy.app:main`; `python -m hernnessy` runs the same `main()`. There are
**no command-line arguments** — behavior comes from the current directory and
the config files below. `cd` into the project you want to work on *before*
launching; the workspace defaults to the directory you launch from.

## Configure a provider

Hernnessy reads TOML config, precedence **project > global > defaults**:

| Scope | Path |
|---|---|
| Global | `$XDG_CONFIG_HOME/hernnessy/config.toml` (usually `~/.config/hernnessy/config.toml`) |
| Project | `<launch-directory>/.hernnessy/config.toml` |

Project-local files live in `.hernnessy/` in the directory you start
Hernnessy from. (`.hernnessy` is anchored at the launch directory, not at a
`workspace_root` override.)

Minimal working config (either file):

```toml
active_profile = "openai"

[providers.openai]
base_url   = "https://api.openai.com/v1"   # Hernnessy appends /chat/completions
model      = "gpt-4o-mini"                 # any model your endpoint serves
api_key_env = "OPENAI_API_KEY"             # NAME of the env var, not the key
# timeout       = 120.0    # per-request timeout, seconds (> 0; default 120)
# retries       = 3        # max attempts on retryable errors (int >= 0; default 3)
# context_limit = 128000   # token budget; blocked when exceeded (default 128000)
```

```sh
export OPENAI_API_KEY="..."   # never put the key itself in config
uv run hernnessy
```

OpenAI-compatible examples: OpenRouter `base_url =
"https://openrouter.ai/api/v1"`, or a local server `base_url =
"http://127.0.0.1:8080/v1"`. For servers that don't check authentication,
point `api_key_env` at *any* environment variable containing a non-empty
dummy value — Hernnessy sends it as `Authorization: Bearer …`, but refuses
to send requests when no key is read. There is no "no key" mode.

**Deployment-style bases (Azure/Foundry `openai/deployments`).** If
`base_url` ends with `/deployments`, Hernnessy inserts `model` as the
deployment name, so `base_url = "https://host/openai/deployments"` and
`model = "my-deployment"` call
`https://host/openai/deployments/my-deployment/chat/completions`. You can
also set `base_url` to a path that already includes the deployment
(`…/openai/deployments/<model_id>`), or to the full endpoint ending in
`/chat/completions`; either is used as-is (never doubled). A query string
on `base_url` is preserved, e.g. `…/openai/deployments?api-version=…`
become `…/openai/deployments/<model_id>/chat/completions?api-version=…`.

**Multiple profiles.** `[providers.<name>]` tables define profiles;
`active_profile` picks one (otherwise the first). Profiles merge per key
across global and project files. Switch at runtime from **Settings →
Provider** or palette **Switch model**. Subagents can pin `model:` but always
use the parent's provider/key.

**Sessions store no secrets**; `api_key_env` records only the variable name.

**Invalid config refuses to start**: Hernnessy prints
`invalid config in <file>: <key>: expected …` and exits with code `2`.
Nothing silently falls back to defaults. Validate your TOML syntax and value
types/ranges (integers where integers are required, no unknown keys inside
`[providers.*]`, `max_iterations`/`tool_output_chars`/`subagent_*` > 0 or
>= 1, `timeout` > 0, `retries` >= 0, `context_limit` > 0, effects
`allow|deny|ask`, …).

**Data directory:** `$XDG_DATA_HOME/hernnessy` (usually
`~/.local/share/hernnessy`), overridable with `data_dir`. `data_dir` applies
after restart; relative paths resolve against the launch directory.

## First run

```sh
cd /path/to/your/project
hernnessy            # or: uv run hernnessy / python -m hernnessy
```

- The most recent session is restored; otherwise an empty session opens.
- If no provider profile is configured, a banner reads *"No provider profile
  configured…"*; if `api_key_env` is unset in your environment, a banner
  names the variable. Sending is disabled until fixed; you can also open
  **Settings** (`ctrl+p` → Settings) to create/edit a profile.
- Type a prompt; **Enter** sends; **Ctrl+Enter** inserts a newline;
  **Ctrl+Enter** delivery is terminal-dependent on some terminals.
- When a mutating tool (`write_file`, `edit_file`, `shell`) or any `ask`
  rule triggers, an approval modal shows the *exact* action. **Deny is
  focused first**; choose *Approve once*, *Always allow (project)*, or
  *Deny*. **Esc = deny.** There is no approval timeout.
- **Esc** cancels a running turn (for a running tool you're asked whether to
  terminate it); **Ctrl+Q** quits (asks first if a turn is running).

### What a turn looks like

```
you> fix the failing test in tests/test_parser.py

assistant
  …streaming Markdown…
▸ read_file   tests/test_parser.py   done      (collapsed; expand to inspect)
▸ shell       uv run pytest -q …     error
  exit 1 …

streaming · openai/gpt-4o-mini     esc cancel   ctrl+p palette   idle
```

Tool blocks show `name · one-line summary · status`
(`running… / done / error / denied / interrupted`); output is collapsed and
truncated; shell output streams live. A `calling <tool>…` placeholder shows
while tool-call arguments stream; raw partial JSON is never shown.

## Using Hernnessy

### Interface

```
┌ title bar: session title ……………………………… workspace ┐
│ transcript   you> … · assistant Markdown · tool blocks │
│ (scroll; "↓ jump to latest" when scrolled up in a turn)│
│ [debug drawer — ctrl+d]                                │
│ input editor (multi-line, history, grows to 10 rows)   │
│ status bar: spinner · activity · detail … profile/model│
│ footer key hints                                       │
└────────────────────────────────────────────────────────┘
```

**Activity states:** `idle` · `streaming` · `calling <tool>…` · `running
tool` · `waiting approval` · `retrying` (with `attempt n/total`); plus
`calling`, `calling X…`, `running tool`, `waiting approval`, `retrying`
statuses from the runner. Right side shows `profile/model` (`no profile`
when unconfigured).

**Cancellation** terminates streaming; a running shell's whole process
group is killed; in-flight tool calls are recorded `interrupted`, never as
success; unanswered calls in a cancelled batch are closed so the session
stays consistent; aborted/error assistant messages are marked; the session
stays usable; partial streamed text is kept. Retryable provider errors
(timeouts, connection errors, HTTP 408/409/425/429, 5xx) are retried with
exponential backoff (0.5 s doubling, capped 8 s) up to `retries`, only if
nothing streamed yet; non-retryable errors (e.g. 401 auth) are reported
naming what to fix; secrets are redacted.

### Keyboard reference

**Chat / input** (letter keys like `q`/`?` act only when input is *not*
focused; **Enter sends in `#input`, toggles tool blocks on transcript**):

| Key | Action |
|---|---|
| `Enter` | Send prompt (in input) · expand/collapse tool block (transcript cursor) |
| `Ctrl+Enter` | Insert newline (terminal-dependent delivery) |
| `Esc` | Context-sensitive — see [Esc ladder](#esc-ladder) |
| `Ctrl+P` | Command palette (everywhere except under an approval modal) |
| `Ctrl+S` | Session picker (chat) |
| `Ctrl+D` | Toggle debug drawer (raw traffic, secrets redacted; `debug_default`) |
| `Ctrl+Q` | Quit (confirm while a turn runs); `Ctrl+C` is intentionally unbound |
| `?` | Help overlay (all keybindings) |
| `q` | Quit (asks first while a turn runs) |
| `Up` / `Down` | On empty input: recall previous prompts; `Down` past newest returns to empty; any edit exits history. With transcript focused: move block cursor. |
| `PageUp` / `PageDown` | Scroll transcript (or approval detail / help); in input, scroll transcript |
| `Tab` / `Shift+Tab` | Move focus |
| `k` / `j`, `Home`, `End`, `Space` | Transcript focused: cursor up/down · first block · jump to latest · toggle block |

**Approval modal:** `←/→` choose · `Enter` confirm · `Esc` = **deny** ·
`PageUp/PageDown` scroll detail · `Tab` cycles buttons; *Deny* is focused
by default; `Ctrl+P` palette blocked while open. Choices: *Approve once* ·
*Always allow (project)* · *Deny (Esc)*.

**Session picker** (`Ctrl+S`): `Enter` open · `n` new · `r` rename
(Enter submits) · `d` delete (confirm; can't be undone; deletes open
session → new session) · `/` filter by title (Esc clears; `Esc` again
closes; in list `Esc` closes) · `j`/`k` move · `●` marks active · `!`
marks corrupt/too-new session files. Sessions listed by recency with
title, `profile/model`, message count, relative time, schema; filter shown
after `/`. *New session* in a turn requires cancelling it first (Esc).

**Confirm modal:** safe option focused first; `Esc` = cancel; `Enter`
activates focused button.

**Help overlay:** `PgUp/PgDn` scroll · `Esc` close (focus returns).

**Settings:** `Ctrl+S` save · `Esc` close (asks to discard if dirty) ·
`←/→` on tab bar switches tab. Inside `Ctrl+P` Settings, `Ctrl+S` here
saves; it doesn't open the picker.

**Cancellation phases:** approval `Esc` denies only that action (the model
may retry differently in the same turn), it does not abort the turn.

### Esc ladder

| Scope | `Esc` does |
|---|---|
| Approval modal | Deny (refusal fed to model; not turn-abort) |
| Confirm modal | Cancel (safe option) |
| Help overlay | Close |
| Command palette | Close, run nothing |
| Session picker, list focused | Close picker |
| Session picker, filter focused | Clear filter, focus list |
| Session picker, rename focused | Hide rename, focus list |
| Settings, clean | Close |
| Settings, dirty | Confirm discard |
| Debug drawer (focus in drawer, open) | Close drawer; focus input |
| Chat, turn streaming/tool running, input focused | Cancel turn (tool: confirm-then-terminate) |
| Chat, idle, input focused (empty or not) | Blur input → transcript; draft preserved |
| Chat, transcript/drawer/button focused | Focus input |
| Chat, idle, nothing to cancel | No-op (never a trap) |

### Command palette

`Ctrl+P`, fuzzy search. Built-in palette minus anything replaced. Hernnessy
commands:

- **New session** · **Switch session…** (picker) · per-session *Switch to
  session: \<title\>* (recent 5; all matching when searching) · per-provider
  **Switch model: \<name\> · \<model\>**
- **Settings** (provider, tools, permissions, subagents, general) ·
  **Toggle debug drawer** · **Export session (Markdown)** · **Export
  session (JSONL)** · **Reload agent definitions** (re-reads
  `.hernnessy/agents/`; also Settings → Subagents → Reload definitions)
- **Cancel turn** (when running) · **Jump to latest** (when scrolled up
  mid-turn) · **Help / keybindings** · **Quit**

Session/model/subagent changes are blocked while a turn runs ("cancel the
turn first (esc)").

### Approvals & permissions

Safe-by-default; enforcement is in the core, not just the UI. Every tool
call is checked *before* execution. What triggers what:

- **Effects:** `allow` · `ask` · `deny`. **Precedence: last matching rule
  wins.** Rules are ordered: *global config* → *project config* →
  *project-remembered*; later rules override earlier ones. **Matching:**
  `action` is the tool name or `"*"`; `resource` is an
  [fnmatch](https://docs.python.org/3/library/fnmatch.html) glob matched
  case-sensitively against any of the call's candidate spellings. `Esc` /
  *Deny* refusals are returned to the model as a tool result ("Denied …
  Do not retry the same action; consider an alternative approach" /
  "Denied by the user…"); the tool never executes; the model may retry
  with a different action in the same turn. `deny` results say permission
  denied. The approval modal shows `tool · requested by … · rule:
  <effect> · <source> (<action> <resource>)` — *which rule produced the
  decision* — plus the exact action: full command + cwd, or file path plus
  full diff/content, truncated for display but "full action runs only if
  approved". Scrollable. Subagent requests show `requested by subagent
  <name>`. No timeout; no silent mutating tool execution.

**Which resource is checked per tool:**

| Tool | Resource checked |
|---|---|
| `read_file`, `write_file`, `edit_file`, `list_dir` | `path`, tried as both workspace-relative (POSIX) and absolute |
| `grep` | `path` (dir or file), same two spellings |
| `glob` | `pattern` (leading `./` stripped); result paths stay inside workspace; excluded dirs skipped |
| `shell` | the exact `command` string |
| `delegate` | subagent `agent` name |

**Shell compound-command guard.** If a command contains shell operators
(`&&`, `||`, `;`, `|`, `>`, `<`, `` ` ``, `$(`, newline), it only matches
rules whose pattern itself mentions an operator. A rule `shell` / `git *` /
`allow` will **not** match `git status && rm …`. Pattern `git *` matches
`git status`; it doesn't match `git status && …`. No `shell` operator
splitting; you see the whole command in the prompt.

**Defaults when no rule matches:**

| Situation | Result |
|---|---|
| Read (`read_file`, `list_dir`, `glob`, `grep`; read-kind tools) inside workspace | **allow** |
| Reads outside workspace | **deny** unless a matching `allow` (or approved `ask`) rule permits |
| `delegate` | **allow** (subagents remain bounded by permission intersection) |
| `write_file`, `edit_file`, `shell`, anything mutating | **ask** |
| Unknown tool / invalid arguments / missing required args | error result to model; nothing runs |

**Workspace scoping (file tools).** All paths resolve against the session
workspace root (`workspace_root` setting; per session; default launch
directory); `..`, absolute-path and **symlink escapes are refused** unless
policy explicitly permits outside access. Escaped-outside checks happen on
resolved real paths. Outputs are sandboxed in result size, not content. An
explicit matching `allow` rule, or approving an `ask`, grants outside
access for that action. Note `shell` is **not** confined to the workspace
(see [Safety](#safety)).

**Remembered rules.** *Always allow (project)* appends an `allow` rule for
*this exact action* (same tool + concrete resource; project scope only —
never global, not just this session). Saved to `.hernnessy/permissions.toml`
(project-local; created on demand):

```toml
[[rules]]
action   = "shell"
resource = "git *"
effect   = "allow"

[[rules]]
action   = "write_file"
resource = "docs/*"
effect   = "allow"
```

(A rule like the `docs/*` above would typically be written in
`.hernnessy/config.toml` under `[[permissions.rules]]`; "always allow"
itself records the concrete action taken.) Remembered rules **merge with
config rules** (they're evaluated last, so they win on conflict) and can be
**reviewed and revoked** in **Settings → Permissions** (remembered rules
deletable; config rules read-only there); `.hernnessy/permissions.toml`
can also be edited directly. Rules in `.hernnessy/config.toml`:

```toml
[[permissions.rules]]
action   = "read_file"
resource = "*"
effect   = "allow"

[[permissions.rules]]
action   = "shell"
resource = "git *"
effect   = "allow"

[[permissions.rules]]
action   = "shell"
resource = "git push*"
effect   = "deny"      # …but not `git push` if `git *` matched first;
                       #  order matters: later rules override

[[permissions.rules]]
action   = "write_file"
resource = ".env*"
effect   = "deny"

[[permissions.rules]]
action   = "*"
resource = "/etc/*"
effect   = "deny"
```

**Subagents get strictly less, never more.** Effective permissions =
intersection of the child's own `permissions` + tools restrictions with
everything the parent could do; `allow < ask < deny`, most restrictive
wins; a child can never gain permissions the parent lacks. Child `ask`
decisions still reach *you* (labeled `requested by subagent <name>`); you
answer; *Always allow* remembers against the parent project (remembered
rules apply to both, still bounded by the child's own restrictions).

### Tools

Fixed v1 tool set (plus `delegate`), each declaring name, description,
JSON-schema; unknown tools / invalid arguments return error results, never
crash. All output is deterministically truncated with explicit markers
(`… truncated: N more characters omitted …`, per-line `… truncated: N
more lines omitted`, `… and N more …`, `… truncated: more matches
omitted`, …); `tool_output_chars` (default 30000) per tool result; truncated
output says what was omitted. `delegate` output is truncated likewise.
Individual tools can be disabled in Settings → Tools / `[tools]`, including
`delegate`. Shell live output streams; in the final result stderr is
appended under `[stderr]` at the end (streamed view shows both streams
live).

| Tool | What it does | Kind |
|---|---|---|
| `read_file` | Read a workspace text file with `1: ` line numbers; `offset` (1-based, default 1), `limit` (default 2000); binary-ish content read with replacement; path must stay in workspace; total + remaining lines shown; output truncated. | read · auto-allow inside |
| `write_file` | Create or overwrite `path` with `content`. Parent directories created. **Atomic replace** (temp + rename + fsync). Reports bytes/lines. | mutate · **ask** |
| `edit_file` | Replace exactly one occurrence of `old` with `new`. `old` must occur **exactly once**; zero or multiple matches are rejected, file unchanged. Atomic replace. | mutate · **ask** |
| `shell` | Run `command` via the shell in the workspace root; `timeout` seconds (default 120); stdout+stderr + `exit N` captured; **non-zero exit returns an error result**; on timeout or cancellation the whole **process group is killed**; no orphan processes; `$ command`, output truncated. Runs with your OS privileges. | shell · **ask** |
| `list_dir` | List a directory (names; dirs first; case-insensitive name order); up to 500 entries; `path` default `.`. | read · auto-allow inside |
| `glob` | Find files matching `pattern` (Python glob syntax, e.g. `**/*.py`); `path` default `.`; workspace only; up to 500; skips `.git`, `.venv`, `__pycache__`, `node_modules`; symlinks escaping workspace dropped; excluded-dir count noted. | read · auto-allow inside |
| `grep` | Regex-search file contents (`pattern`; `path` file-or-dir, default `.`); output `path:line:match-preview` (preview ≤200 chars); recursive; up to 500 hits; skips excluded dirs, binary, >1 MiB files; `(no matches)`. | read · auto-allow inside |
| `delegate` *(added by the runner at top level)* | `delegate(agent, task)`: run named subagent on a self-contained `task`, fresh context; returns its final answer as the tool result. Only at depth 0; disabled with `[tools] delegate=false`. | read-kind · allow · **always intersected** |

**Cancellation** terminates rendering quickly, kills tool process trees,
records `interrupted`, and never records a cancelled action as a
successful result. An `Esc` *denial* at an approval means "don't run this
action", which is different from cancelling a turn.

### Sessions

- **One active session at a time;** all others persist on disk only.
  Launch restores your most recent session; *New session* starts a fresh
  one; *Switch session* replaces the active session with the saved
  transcript (full context) and continues; workspace for tools comes from
  *the session's* recorded `workspace_root`.
- **Storage:** one JSON file per session at
  `<data_dir>/sessions/<id>.json`, `id` =
  `YYYYMMDDTHHMMSS-<6 hex>`. Every write is **atomic** (temp file +
  rename + `fsync`); a crash mid-write cannot corrupt the last committed
  state; leftover temp files are discarded; writes happen as the turn
  progresses (messages, tool calls/results) and at completion. Corrupt
  files are listed flagged in the picker but not modified; session files
  with `schema_version` newer than supported are refused safely
  (unmodified); older schemas are migrated on load with a
  `.json.vX.bak` backup.
- **Session record** (`schema_version: 1`): `id`, `title`, `created_at`,
  `updated_at`, `profile`, `model`, `workspace_root`, `messages[]`.
  Messages: `role` `user|assistant|tool|system`, `content`, assistant
  `tool_calls` (`id`, `name`, `arguments` JSON string); tool results:
  `tool_call_id`, `name`, `content`, `status`
  (`done|error|denied|interrupted`), plus `status` on assistant messages
  when `aborted`/`error`. Tool output included. Titles auto-generated
  (60 chars) from your first message; rename any session. **No secrets in
  session files.** Nothing is deleted automatically; retention is up to
  you; *Delete* (confirmation; can't be undone; closes if currently
  open).
- **Export:** palette *Export session (Markdown)* / *(JSONL)* →
  `<data_dir>/exports/<id>.md` / `.jsonl`. Content: your messages,
  assistant replies + tool calls + results. **Redaction:** when
  `redact_exports` (default true), secrets found in environment variables
  named by your providers' `api_key_env` are scrubbed (`•••`); secrets
  are also redacted in logs, debug view, error bodies, provider error
  text.
- **Context budget, no compaction.** Before each model call Hernnessy
  estimates tokens (≈ `json_length/4 + 4` per message); if the
  conversation (+system prompt +tools request would exceed
  `context_limit`, default 128000) the turn is **blocked with an explicit
  error and guidance** — no truncation, summarisation, or history
  editing. Fail loudly; start a new session (or trim by starting over).
- **Iteration guard.** A turn stops at `max_iterations` (default 50;
  `subagent_max_iterations` for children, default 20) with a clear
  notice; no further model calls. Partial results are saved. Unknown
  tools, invalid args, `denied`, `error`, `interrupted`, `blocked`,
  `max_iterations`, `aborted` outcomes are reported; session stays usable;
  `Esc`-aborted turns can be followed by a fresh prompt.

### Subagents

**Definitions** live project-local in `.hernnessy/agents/*.md` (under the
launch directory), **Markdown body + a documented YAML-frontmatter
subset** (no full YAML; scalar keys + `permissions:` lists; quotes
allowed; unknown extra keys ignored; `.opencode/agents/` files are *not*
imported). Discovered and validated at startup; invalid definitions are
reported (which file + why) and skipped; duplicates (by `name`, default
filename stem) skipped; reload with **Reload agent definitions** /
Settings → Subagents → Reload definitions; invalid reported in Settings
and as a notice.

```markdown
---
name: reviewer                  # default: filename stem
description: Reviews diffs for correctness bugs
model: gpt-4o-mini              # optional model override; parent provider + key
tools: read_file, list_dir, grep, glob   # optional; comma list; "all" or omit
permissions:                    # optional extra restrictions (allow|deny|ask)
  - action: shell
    resource: "git diff*"
    effect: allow
  - action: read_file
    resource: ".env*"
    effect: deny
  - action: "*"
    resource: "/etc/*"
    effect: deny
---

You are a careful reviewer. Check correctness first, style second.
Report findings in severity order with file:line. Do not edit.
```

- `tools:` — restrict to listed tools; known names: `read_file`,
  `write_file`, `edit_file`, `shell`, `list_dir`, `glob`, `grep`. Unknown
  names invalid. Omit or `all` = all tools (still intersected). `delegate`
  is not available to children.
- **Delegation:** the model calls `delegate(agent=<name>, task=…)`. The
  child runs as a **separate model call, fresh conversation** (definition
  system prompt + your task only; nothing else from the parent);
  **depth 1** (children can't spawn children); uses the parent's model
  unless `model:` pins another; child results return as a tool result;
  child intermediate messages are *not* injected into the parent
  transcript; child events aren't streamed to the chat; child uses parent
  approvals (`requested_by=subagent <name>`); cancellation in a child →
  child cancelled, parent told it was cancelled; child error or iteration
  limit → parent receives an error result and can continue; output
  truncated.
- **Concurrency:** `subagent_concurrency` (default 4) bounds concurrent
  children; `subagent_max_iterations` (default 20). *v1 note:* calls in a
  batch currently run sequentially; the concurrency setting exists but
  nothing in a single turn runs children in parallel. (Semantics for
  over-limit queueing vs. refusal are an open BA item, AC-43.)

### Settings

`Ctrl+P` → **Settings**; saved to *project* `.hernnessy/config.toml`
(merge-based: unknown keys, untouched sections, `[[permissions.rules]]`
etc. preserved; only values differing from your *global* effective
config are written as project overrides; remembered rules saved to
`.hernnessy/permissions.toml`; invalid edits rejected; **global config
untouched**). Failed saves keep your edits. On save, config is reloaded
and permission rules rebuilt.

- **Provider** — profiles: New / Delete; Base URL; Model; **API key
  env** (name only; shows `env: set` / `MISSING`); Timeout; Retries;
  Context limit (blank = default); switch active profile. Never shows or
  stores the key itself.
- **Tools** — per-tool switches (all 7); **Output limit**
  (`tool_output_chars`); **Workspace root** (`workspace_root`, default
  `.`, absolute or launch-dir-relative; **applies to new sessions**;
  recorded per session). `workspace_root` applies next new session.
- **Permissions** — effective rules table (effect, action, resource,
  scope, source: `config` global/project + `remembered`); **last matching
  rule wins**; **Delete** removes remembered rules only; config rules
  read-only. `Esc`-remembered "always allow" lands here.
- **Subagents** — discovered definitions + validation errors; concurrency;
  max iterations; reload. `.hernnessy/agents/` itself is edited by hand.
- **General** — **Data dir** (`data_dir`, applies after restart; blank =
  XDG default); **Theme** (e.g. `textual-dark`, `hernnessy-high-contrast`,
  any Textual theme; unknown falls back `textual-dark`); **Reduce
  motion**; **Debug default**; **Effective config** (key → value +
  source `project|global|default`); config file paths shown. `max_
  iterations`, `tool_output_chars`, … in your TOML are preserved; edit
  them in the file (see [Configuration reference](#configuration-reference)).
  Keybindings are read-only.

### Configuration reference

Global `~/.config/hernnessy/config.toml`, project `.hernnessy/config.toml`
(project wins per key; provider profiles merge per field; `[[permissions
.rules]]` accumulate: global first, project after, remembered last;
`[tools]` booleans merge; unknown keys outside `[providers.*]` are kept
in the file but ignored). `XDG_CONFIG_HOME` / `XDG_DATA_HOME` respected.
Everything has a default; an empty or missing file is fine; invalid
values refuse to start.

```toml
active_profile    = "openai"
workspace_root    = "."
data_dir          = "/home/me/.local/share/hernnessy"   # or XDG default
theme             = "textual-dark"
reduce_motion     = false
debug_default     = false
redact_exports    = true
max_iterations    = 50            # integer > 0
tool_output_chars = 30000         # integer > 0
subagent_concurrency   = 4        # integer >= 1
subagent_max_iterations = 20      # integer >= 1

[providers.openai]
base_url      = "https://api.openai.com/v1"
model         = "gpt-4o-mini"
api_key_env   = "OPENAI_API_KEY"   # env var NAME; key read from env
timeout       = 120.0              # number > 0, seconds
retries       = 3                  # integer >= 0 (max attempts)
# context_limit = 128000           # integer > 0; omit → 128000

[tools]
read_file = true
write_file = true
edit_file = true
shell     = true
list_dir  = true
glob      = true
grep      = true
delegate  = true

[[permissions.rules]]
action   = "shell"
resource = "git *"
effect   = "allow"     # allow | deny | ask
```

**Shell commands' remembered `resource`** for "always allow" is the full
command; **`shell` rules only match operators** if the pattern itself
contains one. `fnmatch` `*` in `git *` would match `git status`; guard
still applies to compound commands.

---

## Architecture

### Big picture

```
        ┌───────────────────────────────────────────────────────────┐
        │ HernnessyApp (Textual, app.py)                            │
        │   ChatScreen · transcript · input · status · debug drawer │
        │   ApprovalModal · ConfirmModal · HelpModal                │
        │   SessionPickerScreen · SettingsScreen                    │
        │   command palette (HernnessyCommands provider)            │
        └───────────────┬───────────────────────────▲───────────────┘
           events        │ emit(event)               │ approve(request)
   StreamTextDelta       │                           │ → once|always|deny
   ToolBlockStarted      ▼                           │
   ToolOutputDelta  ┌─────────────────────────────────────────────────┐
   ToolBlockFinished│ Runner (loop.py)                                │
   StatusChanged    │  run_turn → _run_conversation                   │
   Notice/Error     │    1 send wire + tools (SSE stream)             │
   TurnFinished     │    2 accumulate text + tool-call slots          │
                    │    3 permission check per call (permissions.py) │
                    │    4 allow → execute · deny → refusal result    │
                    │      ask  → approval modal → once/always/deny   │
                    │    5 append tool result; repeat                 │
                    │    6 no tool calls → done; guards + retries     │
                    │    delegate → _run_delegate (subagents.py)      │
                    └───────┬─────────────────────┬───────────────────┘
                            ▼                     ▼
                 Provider (provider.py)      Tools (tools.py)
                 httpx AsyncClient           read_file / write_file /
                 POST /chat/completions      edit_file / shell / list_dir
                 stream=true · SSE           glob / grep; truncation;
                 tool-call deltas            atomic writes; process-group
                 retry + backoff             kill; workspace scoping
                            ▼                     ▼
                 ┌─────────────────────────────────────────────────┐
                 │ Sessions (sessions.py)  one JSON per session;   │
                 │   atomic temp+rename; schema v1; export         │
                 │ Config   (config.py)    TOML global+project;    │
                 │   providers; permissions; remembered; validation│
                 └─────────────────────────────────────────────────┘
```

### Component map

| Module | Responsibility |
|---|---|
| `src/hernnessy/app.py` | Textual `HernnessyApp`; `ChatScreen` (transcript rendering incl. restored sessions, streaming Markdown with batched fallback, tool blocks, status, history, jump-to-latest, debug drawer, too-small screen); `ChatInput`; keybindings; `HernnessyCommands` palette; `main()` entrypoint. |
| `src/hernnessy/screens.py` | `ApprovalModal` (once/always/deny, Esc=deny, scroll, rule attribution); `ConfirmModal`; `HelpModal`; `SessionPickerScreen` (filter/rename/delete/new); `SettingsScreen` (Provider/Tools/Permissions/Subagents/General); too-small handler. |
| `src/hernnessy/loop.py` | UI-independent `Runner`; `run_turn`; conversation loop; event dataclasses (`StatusChanged`, `StreamTextDelta`, `ToolBlockStarted`, `ToolOutputDelta`, `ToolBlockFinished`, `Notice`, `ErrorBlock`, `TurnFinished`, `ApprovalRequest`); permission evaluation hook; resource-candidate extraction; approval flow incl. remembered-rule persistence; `delegate`; retries; cancellation + shielded session saves + `uncancel`; context check; iteration cap; `SYSTEM_PROMPT`. |
| `src/hernnessy/provider.py` | `stream_chat`: OpenAI-compatible streaming; `TextDelta` / `ToolCallDelta` / `StreamDone`; `ProviderError` classification (retryable/timed_out/status; 408/409/425/429 + 5xx); timeout; overall stream deadline; SSE `[DONE]`; malformed lines skipped; `redact` secret scrubbing; `to_wire`. |
| `src/hernnessy/tools.py` | `default_tools()`; `Tool` registry (name/description/JSON-schema/kind `read|mutate|shell`; extensible; MCP slot-in ready); handlers; `resolve_inside` workspace scoping + symlink resolution + `allow_outside`; truncation; atomic `_atomic_write_bytes`; shell spawn in own session, pumps, kill process group; `tool_summary`; `tool_schemas`. |
| `src/hernnessy/permissions.py` | `Rule(action, resource, effect, source, scope)`; `evaluate` (last match wins; fnmatch; `*`; shell-operator guard; per-tool kind; read-inside default; reads-outside deny; `delegate` allow; ask writes/shell; outside checks); `intersect` (most restrictive; subagents); `describe`. `READ_TOOLS`. |
| `src/hernnessy/subagents.py` | `.hernnessy/agents/*.md` loader; frontmatter subset (`name`, `description`, `model`, `tools`, `permissions` action/resource/effect); `KNOWN_TOOLS`; validation + skipped errors; `SubagentDef`. |
| `src/hernnessy/sessions.py` | `Session`, `SessionStore`; atomic writes + `fsync`; id generation; title; schema version + migration backup + refusal of newer; listing (recency, corrupt flagging); rename/delete; `most_recent`; export Markdown / JSONL; secret redaction; `SessionCorruptError`, `SessionSchemaError`. |
| `src/hernnessy/config.py` | `Settings`, `ProviderProfile`, `LoadedSettings`; TOML loading; XDG paths; global+project merge; precedence project > global > defaults; validation + `ConfigError`; `[permissions.rules]`; `[tools]`; remembered `.hernnessy/permissions.toml`; `save_project_settings` (merge-preserving); `save_remembered`; `effective_rules`; `effective_config_lines`. |

### Agent loop, in detail

1. **`run_turn(session, user_text, emit, approve)`.** Resolve session
   workspace; append `user` message; auto-title; pick provider profile
   (`active_profile` or first) + `api_key_env` value; key/profile
   problems → error turn; save session. Provider requests carry
   `SYSTEM_PROMPT` + full session history (converted by `to_wire`) +
   tool schemas for enabled tools + `delegate` (depth 0 only; child
   `depth=1` uses its own restricted tools + definition system prompt).
   No truncation or summarisation of history; session messages are
   append-only in v1.
2. **Iterations.** Repeat up to `max_iterations`. Each iteration: rebuild
   wire; check context estimate vs `context_limit`; stream. **Context
   overflow → blocked**. **Retry** retryable `ProviderError`s with
   backoff if no output yet; `retries` attempts; status `retrying`;
   provider errors → `ErrorBlock`; retryable errors after retries
   reported with attempts. **Streaming:** text deltas forwarded; tool
   calls accumulated per `index` with `id`, `name`, streamed `arguments`
   JSON; `calling <name>…` status; placeholder; partial text kept on
   abort/error (marked); nothing recorded as success after cancellation.
   **Assistant** message (`content`, `tool_calls[]`) appended. No tool
   calls → `TurnFinished("done")`. Save after appends.
3. **Per call** (in order; batched calls run one at a time): parse JSON
   arguments (must be object); require `id`, `name`, `arguments`; verify
   known tool + required fields; summary; build resource candidates;
   **`_evaluate`**; `deny` → refusal result; `ask` → `ApprovalRequest`
   (`detail`, `meta`, `requested_by`); `approve()` returns `once` /
   `always` / `deny`. `always` → `Rule(action=name, resource=<concrete
   first resource>, effect=allow, source=remembered, scope=project)`;
   append; persist all remembered rules to `.hernnessy/permissions.toml`
   (failure to persist logs, doesn't kill); `allow_outside` set when
   explicitly allowed/outside-approved. `deny` → `Denied` result;
   **tool never executes**. `kind` (`read`/`mutate`/`shell`) feeds
   read-side permission kind; **`delegate`** handled by runner not tool
   registry; `ToolContext(workspace_root, output_chars, allow_outside)`;
   sync tools run in a thread; async tools awaited; output/error chunks
   streamed; `ToolError` → `error` result; unknown + invalid args →
   `error` result; result appended as `tool` message + status + saved;
   `ToolOutputDelta` live.
4. **Cancellation (Esc / Ctrl+Q / cancel-turn).** Cancel during streaming
   → abort; cancel during approval → `deny`-style `interrupted` result
   or turn abort per Esc ladder; cancel during tool → confirm; tool
   killed/interrupted; currently interrupted call gets an `interrupted`
   result; **all remaining calls in the batch get synthetic `interrupted`
   results** so the wire stays valid; session saved (cancellation-safe
   `_save_quiet` with `uncancel` + retry); `TurnFinished("aborted")`.
   Session reusable. (App-level *Esc=deny* in the approval modal is
   distinct from cancelling the turn.)
5. **Subagent `_run_delegate`.** Look up definition; `agent` + `task`
   required; `task` non-empty; child profile `model` override; child
   messages `[user task]`; `system_prompt=definition.system_prompt`;
   `depth=1`; `child_rules=definition.rules`; `definition.tools`
   filters; `max_iterations=subagent_max_iterations`; `child permissions =
   intersect(parent_effective, child_rules); most restrictive wins`;
   `kind="read"` reads + explicit rules still evaluated; child events
   suppressed; child approvals forwarded with `requested_by=subagent
   <name>`; `_semaphore(subagent_concurrency)`; `save=None`. Outcomes:
   `done` → final text or `(subagent returned no text)`; `aborted` →
   `interrupted`; other (`error`, `blocked`, `max_iterations`, …) →
   error result `Subagent ended with status …`. No recursion; no shared
   conversation; no child transcript injection.

### Permission pipeline, in detail

- **Rule shape:** `{ action, resource, effect }` + `source`
  (`config|remembered|definition`) + `scope` (`project`, or `global`
  for global-config rules). `[[permissions.rules]]`. Remembered format
  stores only action/resource/effect. Subagent `permissions:` lists.
- **Order:** global config → project config → remembered; then appended
  remembered at runtime; per-call matching scans *all* rules; **later
  matches override earlier**; `deny`/`ask`/`allow` anywhere matching
  wins by recency, not by effect strictness (subagents *add* `intersect`
  on top; remembered "always" added last, so it can override a matching
  `ask`, but a matching `deny` earlier is itself overridden only by a
  later matching rule — typical pattern: `allow` first, `deny` last for
  exceptions).
- **Matching candidates.** Paths: workspace-relative POSIX + absolute;
  symlinks/`..` resolved; `_norm_candidates`. `glob`: pattern minus
  leading `./`. `shell`: full command. `delegate`: agent name. Shell
  operator detection + guard. Pattern `*`, `name`, `name*`, `dir/*`,
  `**`, etc. per fnmatch. `resource` matching is on concrete resources;
  you can't match on tool *arguments* other than command/path/pattern/
  agent.
- **Inside/outside.** Workspace-relative and absolute inside-workspace
  spellings both match; outside-workspace checks use resolved paths;
  symlink escapes count as outside; reads outside denied by default;
  explicit matching `allow` permits; approved `ask` permits for the
  action; `deny` wins if the *last matching rule* says deny. `shell`
  isn't path-checked.
- **Subagent intersection.** `parent_effective(tool, resource) ∩
  child(tool, resource)`. Parent `deny` blocks child `allow`. Parent
  `ask` + child `allow` → `ask`. Parent `allow` + child `ask` → `ask`.
  Child `deny` → `deny`. Child with no matching rule: `ask`-style
  *neutral allow* for evaluation, so the **parent's** restrictions are
  the floor; child can only *tighten*. `tools:` removes tools entirely.
  Child `kind="read"` reads inside workspace are allowed only if parent
  also allows.

### Provider wire format

`POST {base_url}/chat/completions`, `Authorization: Bearer <key from
api_key_env>`, `Content-Type: application/json`, body `{model, messages,
stream: true, tools?}`. The endpoint URL is resolved from `base_url` and
`model`: a base ending in `/deployments` inserts the model id
(`…/openai/deployments/<model_id>/chat/completions`), a base already
ending in `/chat/completions` is used as-is, and any other base just gets
`/chat/completions` appended. OpenAI-style messages; assistant `tool_calls`
`[{id, type: "function", function: {name, arguments}}]`; tool results
`{role: "tool", tool_call_id, content}`; system prompt prepended. SSE
`data:` lines; `[DONE]`; `choices[].delta.content`; `choices[].delta.
tool_calls[].{index,id,function.{name,arguments}}`; `finish_reason`.
Timeouts per read + connect (≤10 s connect; per-request `timeout`;
overall stream deadline `max(timeout*20, 300)s`). Secrets (key, bearer
tokens, provider key value) scrubbed from UI/log/error output. No
telemetry; only outbound traffic is to your configured provider.

### Cancellation, persistence, retries

- Cancelled turns never lose committed saves; cancelled tool processes
  are killed (group `SIGKILL`); incomplete calls closed; session JSON
  remains valid; atomic writes mean crash-safe commits. `_save_quiet`
  shields saves during cancellation; `uncancel()` used around catches;
  `asyncio.gather(..., return_exceptions=True)`. Shell `CancelledError`
  propagates after killing. 
- Shell tool `timeout` → kill + `command timed out after Ns`; `Esc`
  cancel → kill + `interrupted`; process groups `start_new_session=True`.
- Retries: exponential backoff `min(0.5 * 2**(n-1), 8)s`; `retries` =
  total attempts (≥1 used); only if `not got_event`; 408/409/425/429/
  5xx; timeouts; connection errors; stream deadline. `ProviderError`
  `retryable`, `timed_out`, `status`. `_failure_text` names env var on
  401, timeout, attempts on retryable.

### Repository layout

```
src/hernnessy/
  app.py  screens.py  loop.py  provider.py  tools.py
  permissions.py  subagents.py  sessions.py  config.py
  __init__.py  __main__.py
tests/                 # pytest + Textual Pilot; domain + UI + regression; ~129
docs/
  requirements/agent-harness.md   # approved v1.0 requirements, D1–D17, FR-1…35, AC-1…69
  tui/agent-harness.md            # approved Textual design spec; keybindings; Esc ladder; OQs
  qa/agent-harness.md             # QA report, AC/P-* traceability; PASS
  devops/ci.md                    # CI runbook
scripts/verify.sh
.github/workflows/verify.yml      # verify-only CI
AGENTS.md                         # contributor/agent notes for this repo
pyproject.toml  uv.lock
```

### Known accepted deviations (v1)

- Context overflow stops the turn; it doesn't *evict* anything; "remove
  messages" guidance really means start over (no message editing in v1).
- `.hernnessy/` (config, permissions, agents, remembered) is anchored at
  the **launch directory**, not at `workspace_root`.
- `workspace_root` changes apply to **new** sessions; `data_dir` applies
  after restart; session `workspace_root` is recorded per session.
- Shell `timeout` is per command, no timeout on approvals; shell
  `stdout`+`stderr` both stream; in the model result `stderr` is hoisted
  to a trailing `[stderr]` section. Shell process kill uses process-group
  `SIGKILL`.
- Streaming uses append-only Markdown with batched re-render fallback; a
  trailing streaming cursor glyph isn't rendered; reduce-motion disables
  spinner animation, not output.
- Subagent concurrency limit exists but batched delegation currently
  runs **sequentially**; no parallel delegation in v1; over-limit
  queue-vs-refuse is unresolved (AC-43); no child event streaming.
- `macOS` likely works but untested; **Linux only** v1; **no Windows**.
- No context compaction, token/cost tracking, MCP, web tools, OS
  sandbox, multi-session tabs, retention policy, screen-reader
  guarantee, keybinding editing, prompt templating.

---

## Safety

- **Approval gates are the control.** No mutating tool runs without an
  explicit `allow` rule or *your* approval; approvals show the exact
  action; `Esc`/deny stops it; denials are reported back to the model,
  which must not retry the same action. Cancellation kills processes.
- **No sandbox.** Shell commands run with *your* OS privileges in the
  workspace directory; nothing stops a *shell command itself* from
  reading/writing outside the workspace; `shell` rules match the command
  string only. Workspace scoping + symlink/`..` checks apply to the
  **file tools**, not `shell`. Review what you approve; use OS-level
  sandboxing yourself if needed. Prompt injection from files/web/tool
  output is a real risk; only `allow` what you trust.
- **Workspace scoping for file tools:** `read_file`, `write_file`,
  `edit_file`, `list_dir`, `glob`, `grep` confine paths to the session
  workspace unless policy explicitly permits outside; symlinks and `..`
  can't escape; `glob` drops out-of-workspace matches. `glob`/`grep`
  skip `.git`, `.venv`, `__pycache__`, `node_modules`; `grep` skips
  binary/oversized; `list_dir` shows dotfiles. `glob` matching hidden
  files depends on Python glob semantics.
- **Secrets:** keys are read from environment variables; `api_key_env`
  stores only the name; keys are never written to config/session files;
  provider errors, debug drawer, logs, exports scrub secrets (known key
  value + `Bearer` tokens); exports additionally scrub env values when
  `redact_exports`. Your shell commands and tools see your real
  environment; approve accordingly.
- **Privacy:** local-first; only outbound traffic is to your configured
  provider; no telemetry; session data stays in `data_dir`. Honest
  caution: everything you send goes to your model provider; approvals
  gate *actions*, not what the model *sees* in your conversation/files
  it reads inside the workspace.
- **Atomicity & schema:** session + config writes are atomic; sessions
  are schema-versioned; corrupt/too-new files are refused or flagged
  untouched; older schemas migrate with backup.
- **In-session rule:** nothing read from files, web, or tool output can
  rewrite your rules; rules come from *your* config + remembered
  approvals + agent definitions you wrote. `.hernnessy/agents/*.md`
  bodies *are* instructions to children you chose to add; their
  `permissions` only ever *tighten*, never loosen, what you allow.
  (Definitions are loaded only from project `.hernnessy/`, not from
  `.opencode/`, and a `model` override can pin a different model but
  not a different provider/key.)

## Troubleshooting

| Symptom | Fix |
|---|---|
| `invalid config in … : <key>: expected …`, exit code 2 | Fix TOML syntax/value/type in the named file + key; invalid config refuses to start. Check ints vs. strings, no unknown keys under `[providers.*]`, `effect` = allow/deny/ask, positive ranges; `~/.config/hernnessy/config.toml` vs project `.hernnessy/config.toml`. |
| Banner: no provider profile | `[providers.X]` + `active_profile = "X"`; Base URL; Model; `api_key_env`. Or `Ctrl+P` → Settings → New. |
| Banner: missing API key; env var `X` not set | `export X="…"` in your shell *before* launching; `X` is `api_key_env`, not the key; Hernnessy checks `os.environ[X]` non-empty at send time. Local servers still need a non-empty dummy value. |
| `HTTP 401` | Check key value in `X`, provider account, `api_key_env`, `base_url`. Hernnessy names `X`. |
| `HTTP 429` / `HTTP 5xx` / timeout | Retried with backoff up to `retries`; reduce rate; check provider status; raise `timeout`; non-retryable 4xx reported as-is. `request timed out after Ns`. |
| `connection error` | Check `base_url` reachable; include `/v1` (or `/openai/deployments` for deployment-style endpoints); provider up; DNS/proxy. Hernnessy appends `/chat/completions`, inserting `<model_id>` after `/deployments`. |
| Provider errors on streaming/tool calls | Confirm SSE streaming + tool-calling support on the provider; "OpenAI-compatible" varies. |
| Context limit reached; turn blocked | Start a new session (`Ctrl+S` → `n`, or palette New session); sessions aren't compacted; check `context_limit`. |
| Stopped — max iterations reached | `max_iterations`; break the task up; check `max_iterations` value; `subagent_max_iterations`. |
| Permission denied / `denied`; writes keep asking | Check last matching rule ordering; `allow` must come after `deny` to win; `*`; path spellings; `shell` operator guard; `deny` in a later rule; subagent `intersect`. `Ctrl+P` → Settings → Permissions shows effective rules + source; *Always allow* persists per project. Outside-workspace reads denied; writes need approval/allow. |
| `path outside workspace` | Path escapes session workspace (`..`, absolute, symlink); explicit `allow` rule or approve `ask`; `workspace_root`. |
| `old string not found` / `old string occurs N times` | `edit_file` needs `old` to match exactly once; read file; add context; no-op edits rejected; file unchanged. |
| `unknown tool`, `invalid arguments`, `missing …` | Tool name + JSON object args per schema; required fields; `[tools]` disabled list; unknown tools return error, not crash. `read_file` needs `path`; `edit_file` `path`,`old`,`new`; `write_file` `path`,`content`; `shell` `command`; `grep` `pattern`. |
| `unknown subagent`; agent definition skipped | Check `.hernnessy/agents/<name>.md` under **launch** directory; `name`; opening/closing `---`; non-empty body; `permissions[i].effect`; `permissions[i].resource`; `tools` names; duplicate `name`. **Reload agent definitions**; Settings → Subagents shows errors. `.opencode/agents` not imported. |
| Shell `command timed out`, `exit N`, `[stderr]` | `timeout`; output truncated; check `[stderr]`; `exit N`; non-zero returns error; long-running cancelled commands killed. |
| Shell output `… truncated …`; tool output truncated | `tool_output_chars`; per-tool caps (500 entries, 1 MiB grep, 2000 read lines); truncation markers; ask narrower reads/searches. |
| Session picker `corrupt`, `schema vX > supported vY`, `!` | File untouched; restore backup; older schemas auto-migrate `.json.vX.bak`; can't open newer-schema session with this Hernnessy; don't hand-edit; session restored `aborted`/`error`. |
| `Terminal too small` | Needs 80×24; resize. |
| `Ctrl+Enter` inserts nothing / sends instead | Terminal can't distinguish `Ctrl+Enter` from Enter (kitty protocol vs plain); known v1 caveat; check `textual keys`; use palette/newline alternative in your terminal; `Ctrl+S` may conflict with XON/XOFF flow control on some terminals; palette *Switch session…* is the guaranteed fallback. |
| `?` or `q` types into input | Letter keys work when transcript is focused; `Esc` to blur; `Ctrl+P` palette works anywhere. |
| Settings `workspace_root` / `data_dir` change didn't apply | `workspace_root` applies to **new** sessions; `data_dir` after restart; both anchor at launch directory. |
| Settings saved but no permissions change | `[[permissions.rules]]` in config read-only in Settings; edit file + restart; only remembered rules are deletable in-app; saved merges preserve untouched keys. |
| Missing API key can't send | `_banner_blocking`; see banner; `Ctrl+P` → Settings; export key; `refresh_banner`. |
| Crash leftover `.tmp` / `.XXX.tmp` files | Atomic write temps are discarded; last committed file loads; safe to remove stray temp files. |

---

## Development & verification

Repo tooling (this repo's `AGENTS.md`):

```sh
uv sync --frozen --all-groups
uv run --all-groups ruff check .
uv run --all-groups ruff format --check .    # `ruff format .` to fix
uv run --all-groups ty check
uv run --all-groups pytest -q

scripts/verify.sh                            # same four, in order
```

- In agent shells `uv` may not be on PATH; `.venv/bin/uv` exists.
- Fix formatting: `.venv/bin/uv run --all-groups ruff format .`.
- Single test: `.venv/bin/uv run --all-groups pytest -q <path>::<test_name>`.
- `pytest` exit 5 = no tests collected, not a pass. Suite needs no
  network/secrets (fake transports); ~129 tests incl. Textual Pilot
  UI tests. Python 3.14. `ruff` + `ty` clean.
- **CI:** `.github/workflows/verify.yml` (`verify`; push + PR; pinned
  actions `actions/checkout@v7.0.1`, `astral-sh/setup-uv@v10.4.2`;
  Python 3.14; `uv sync --frozen --all-groups`; **four independent
  jobs run in parallel**, one per check: ruff check · ruff format check ·
  `ty` · `pytest`; `contents: read`; concurrency cancel; no secrets;
  Linux; nothing deployed). Verify-only. See `docs/devops/ci.md`. (CI
  takes effect on push; branch protection is a repo-setting follow-up
  needing approval.)
- **Tests for contributors** must not weaken checks; bugs are fixed in
  source; test fixture rules apply. Project conventions: keep changes
  consistent; verify sequence before committing.

**Extensibility.** `Runner(tools=…, definitions=…)`, `default_tools()`;
new tool providers (e.g. an MCP client) register `Tool`s without changing
the loop; permission `action`/`resource` matching already applies; no MCP
ships in v1; depth-1 subagents; provider layer is one `stream_chat`
client interface. Requirements D1–D17, FR/AC, approved TUI spec, QA
traceability in `docs/`. `hernnessy-high-contrast`; reduce-motion;
`debug_default`; keyboard-only operation; status/errors not conveyed by
colour alone (high-contrast available).

## Known v1 limitations

Explicitly **not** in v1: MCP, web fetch/search, todo/plan tool, OS
sandbox/containers, token/cost tracking, context compaction, remote/
shared sessions, multi-user, multi-session tabs, multi-agent
orchestration beyond parent→child, depth >1, autonomous background
agents, image/audio input, rich media/web UI, plugin marketplace,
keybinding editing, session retention/cleanup, screen-reader promises,
macOS/Windows support, non-Linux. Concurrency/queue semantics for excess
subagent calls unresolved (AC-43); several Pilot/manual checks
(terminal key delivery for `Ctrl+Enter` / `Ctrl+S`, glyph/HC legibility)
remain; see QA report. Context guard is *estimated* tokens, not provider
token counts. `render` of huge transcripts re-renders per session
restore, not per token.

## Further reading

- `docs/requirements/agent-harness.md` — approved v1.0 requirements,
  decisions **D1–D17**, FR-1…FR-35, AC-1…AC-69.
- `docs/tui/agent-harness.md` — approved Textual design spec: layout,
  keybindings, Esc ladder, modals, settings, debug, **all 19 OQs
  resolved** (incl. OQ3 `Ctrl+Enter`), test inventory.
- `docs/qa/agent-harness.md` — QA report; **PASS**; AC/P-* traceability;
  known gaps.
- `docs/devops/ci.md` — CI/verify runbook.
- `AGENTS.md` — contributor/agent notes; verify commands; pipeline.
- `scripts/verify.sh`, `.github/workflows/verify.yml`.
