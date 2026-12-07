# build-harness — agent notes

## Stack & setup
- Python `>=3.14`, managed exclusively with uv (`pyproject.toml` + `uv.lock`).
  Add deps with `uv add` / `uv add --dev` / `uv add --group <name>`; don't use
  pip/Poetry, and don't edit `uv.lock` by hand.
- Runtime dependency: Textual (`textual-dev` in the `dev` group). Tooling
  lives in separate dependency groups — `lint` (ruff), `test` (pytest,
  pytest-cov), `type-checker` (ty) — so plain `uv run`/`uv sync` does NOT
  install ruff/pytest; use `--all-groups`.
- `.venv/` is gitignored. In agent shells `uv` may not be on PATH —
  `.venv/bin/uv` exists; prefix commands with `.venv/bin/uv run` or
  activate `.venv` first.

## Verify (in order)
```sh
.venv/bin/uv run --all-groups ruff check .
.venv/bin/uv run --all-groups ruff format --check .   # run `ruff format .` to fix failures
.venv/bin/uv run --all-groups ty check
.venv/bin/uv run --all-groups pytest -q
```
- Single test: `.venv/bin/uv run --all-groups pytest -q <path>::<test_name>`
- Put tests under `tests/`. Note: `pytest` exit 5 = no tests collected.

## Subagents (`.opencode/agents/`)
Pipeline: **business-analyst → tui-designer → build → code-reviewer → qa → devops**
(tui-designer joins only for TUI/UI work).
Subagents start with fresh context — always pass the story/doc path, never
assume they saw earlier conversation.

- `business-analyst` — researches best practices/competitors (with citations),
  writes requirements/stories with testable acceptance criteria under `docs/`.
  Edits only `docs/**`; no shell.
- `tui-designer` — designs Textual screens/layouts/TCSS/keybindings from BA
  requirements; writes design specs under `docs/tui/`. Edits only
  `docs/tui/**`; no shell.
- `code-reviewer` — read-only review (no edit, no shell); findings in severity
  order with `file:line`.
- `qa` — traces BA acceptance criteria to tests under `tests/` and reports
  under `docs/qa/`; cannot edit source — defects go back to build.
- `devops` — CI workflows (`.github/workflows/`), scripts, runbooks; local
  verify allowed, push/deploy require approval.

## Implemented (Hernnessy v1)
- Package layout: `src/hernnessy/` (hatchling wheel); console script
  `hernnessy` = `hernnessy.app:main`; also `python -m hernnessy`.
- `[tool.ruff]` only sets `extend-exclude = [".agents"]` (vendored skills);
  ruff/ty otherwise run with defaults. No `[tool.ty]` config yet.
- Still absent: README, CI workflow, `opencode.json` — check the tree
  before referencing them.
