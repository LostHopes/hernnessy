# CI — Hernnessy v1

## What runs

Workflow: `.github/workflows/verify.yml` (name: `verify`)

- Triggers: `push` and `pull_request` (all branches; no branch filter).
- Runner: `ubuntu-latest` only (Linux is the v1 scope; no OS/Python
  matrix). The workflow runs **four independent jobs in parallel**, one
  per verify check; GitHub schedules them concurrently when runner
  capacity is available.
- Per-job timeout: 15 minutes. The test suite takes ~80 s locally;
  fresh-install overhead in CI accounts for the headroom.
- Permissions: least-privilege `contents: read` (top-level). No job
  needs secrets, tokens, or deploy credentials — the tests use fake
  transports and need no network.
- Concurrency: runs are grouped by workflow + PR number (or ref), with
  `cancel-in-progress: true`, so a superseded PR run is cancelled rather
  than left to finish.
- Actions are pinned to exact releases (no `@main` / `@latest`):
  `actions/checkout@v7.0.1`, `astral-sh/setup-uv@v10.4.2`.

Setup steps, in order, **repeated in each job** (jobs don't share a
checkout or environment; shared uv caches are keyed on `uv.lock`):

1. `actions/checkout` — check out the commit/PR merge commit.
2. `astral-sh/setup-uv` with `enable-cache: true` and
   `cache-dependency-glob: "uv.lock"`, so uv's cache is keyed on
   `uv.lock`; also sets Python 3.14 (from `requires-python = ">=3.14"`
   in `pyproject.toml`).
3. `uv python install 3.14`
4. `uv sync --frozen --all-groups` — frozen/locked install including
   every dependency group (`dev`, `lint`, `test`, `type-checker`).
   A plain sync would not install ruff/pytest/ty, which live in
   separate groups.

Then each job runs **exactly one check**. The arguments are identical to
the local `AGENTS.md` sequence after the runner prefix
(`.venv/bin/uv run` locally, `uv run` in CI, where there is no
pre-existing `.venv`). Splitting checks across jobs shortens wall-clock
time (they no longer wait on each other) at the cost of repeated
checkout/sync work per job; a failed job is attributable to exactly one
check.

| Job (check name `verify / …`) | Command |
|---------|---------|
| `Lint (ruff check)` | `uv run --all-groups ruff check .` |
| `Format check (ruff format)` | `uv run --all-groups ruff format --check .` |
| `Type check (ty)` | `uv run --all-groups ty check` |
| `Test (pytest)` | `uv run --all-groups pytest -q` |

There is no deploy job. CI here is verify-only; nothing is published,
containerized, or sent to any environment.

## Reproducing locally

Exact equivalent of the AGENTS.md sequence:

```sh
.venv/bin/uv run --all-groups ruff check .
.venv/bin/uv run --all-groups ruff format --check .
.venv/bin/uv run --all-groups ty check
.venv/bin/uv run --all-groups pytest -q
```

Or run the wrapper script, which executes the same four commands
serially in the same order and stops at the first failure
(`set -euo pipefail`; this mirrors `AGENTS.md`, it does not reproduce
CI's parallel scheduling):

```sh
scripts/verify.sh
```

Notes:

- In agent shells `uv` may not be on PATH; `.venv/bin/uv` exists there.
  On a fresh clone first create/sync the environment, e.g.
  `uv sync --frozen --all-groups`.
- If the format check fails, fix with
  `.venv/bin/uv run --all-groups ruff format .` and re-run.
- `pytest` exit code 5 means no tests were collected (not a pass).
- No network or secrets are needed by the test suite itself (fake
  transports), although a first `uv sync` downloads packages.

## Status of this change

The workflow has been validated locally only: YAML parses, the
structure keeps the four independent jobs in parallel, the command
strings match `AGENTS.md`, and the full local verify sequence passes.
The `scripts/verify.sh` wrapper was checked with `bash -n` when added
(shellcheck not run); it runs the four checks serially. GitHub Actions
has **not** run yet — the workflow only takes effect once it is pushed
to GitHub, so no CI pass is claimed here.

## Follow-ups needing approval

Nothing below was done by this change; each item needs explicit approval
(parent/human) before anyone runs it:

1. **First push enabling CI** — commit `.github/workflows/verify.yml`
   (plus `scripts/verify.sh` and this file) and push to GitHub. Push and
   PR creation are approval-gated; do not run them unprompted.
2. **Branch protection on the default branch** (repository settings,
   not code) — suggested rules:
   - Require a pull request before merging.
   - Require status checks to pass, selecting **all four** `verify`
     checks from this workflow: `verify / Lint (ruff check)`,
     `verify / Format check (ruff format)`, `verify / Type check (ty)`,
     `verify / Test (pytest)`. There is no single `verify / verify`
     check anymore; update any pre-existing required checks that name it.
   - Require branches to be up to date before merging, and dismiss
     stale approvals on new pushes.
   - Block force pushes / deletions on the protected branch.
3. **Dependabot for GitHub Actions** (optional, repository settings or a
   `.github/dependabot.yml` change) — to propose bumps of the pinned
   action versions above instead of editing them by hand.
4. **Deploy automation** — none exists and none is implied. If a deploy
   is ever wanted, it must be a separate manual `workflow_dispatch`
   job behind an approval `environment`, with its target and
   credentials named explicitly. Until then, no environment, secret,
   or credential is required by CI.

## Rolling back this CI change

CI-only and verify-only, so rollback is simply reverting/removing
`.github/workflows/verify.yml` (and, if desired, `scripts/verify.sh`);
no application code, data, or infrastructure is affected. Local verify
via `AGENTS.md` / `scripts/verify.sh` keeps working without the
workflow.
