#!/usr/bin/env bash
# Local equivalent of .github/workflows/verify.yml and the AGENTS.md
# verify sequence. Run from anywhere; it changes to the repo root first.
# Prerequisite: a synced environment, e.g. `uv sync --frozen --all-groups`
# (uses .venv/bin/uv when present, as in agent shells where uv may not
# be on PATH).
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."

.venv/bin/uv run --all-groups ruff check .
.venv/bin/uv run --all-groups ruff format --check .
.venv/bin/uv run --all-groups ty check
.venv/bin/uv run --all-groups pytest -q
