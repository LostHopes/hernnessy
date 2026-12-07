"""Permission policy evaluation for Hernnessy (FR-15, FR-16).

Rules are evaluated in order and the last matching rule wins. A rule matches
when its action equals the tool name (or "*") and its resource pattern
matches the concrete resource string via fnmatch. With no matching rule the
default posture applies: reads inside the workspace are allowed, reads
outside it are denied, delegation is allowed, and writes/shell ask.
"""

from __future__ import annotations

import fnmatch
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

Effect = Literal["allow", "deny", "ask"]

READ_TOOLS = frozenset({"read_file", "list_dir", "glob", "grep"})


@dataclass(frozen=True)
class Rule:
    action: str
    resource: str
    effect: Effect
    source: str = "config"  # config | remembered | definition
    scope: str = "project"  # project | global


@dataclass(frozen=True)
class Decision:
    effect: Effect
    rule: Rule | None = None
    # Why the default posture produced this effect (no rule matched).
    default_reason: str = ""

    @property
    def from_rule(self) -> bool:
        return self.rule is not None


def describe(decision: Decision) -> str:
    """Human-readable deciding-rule label for the approval modal (AC-31)."""
    if decision.rule is not None:
        r = decision.rule
        return f"rule: {decision.effect} · {r.source} ({r.action} {r.resource})"
    return f"rule: {decision.effect} · {decision.default_reason}"


_SHELL_OPERATORS = ("&&", "||", ";", "|", ">", "<", "`", "$(", "\n")


def _matches(rule: Rule, tool: str, resource: str | Sequence[str]) -> bool:
    if rule.action != tool and rule.action != "*":
        return False
    candidates = (resource,) if isinstance(resource, str) else tuple(resource)
    for cand in candidates:
        if (
            tool == "shell"
            and any(op in cand for op in _SHELL_OPERATORS)
            and not any(op in rule.resource for op in _SHELL_OPERATORS)
        ):
            # A pattern like "git *" must not allow "git status && rm ...":
            # compound commands match only if the pattern itself mentions
            # an operator.
            continue
        if fnmatch.fnmatchcase(cand, rule.resource):
            return True
    return False


def _outside_workspace(resource: str, root: Path) -> bool:
    """True when the path/pattern's literal prefix escapes the workspace."""
    parts: list[str] = []
    for part in Path(resource).parts:
        if any(ch in part for ch in "*?["):
            break
        parts.append(part)
    base = Path(*parts) if parts else Path(".")
    candidate = base if base.is_absolute() else root / base
    try:
        candidate.resolve().relative_to(root.resolve())
    except ValueError:
        return True
    return False


def evaluate(
    tool: str,
    resource: str | Sequence[str],
    rules: list[Rule],
    *,
    workspace_root: Path | None = None,
    neutral_default: bool = False,
    tool_kind: str | None = None,
) -> Decision:
    """Evaluate policy for one tool call; last matching rule wins.

    ``resource`` may be several candidate spellings of the same target
    (e.g. workspace-relative and absolute paths); a rule matches when it
    matches any candidate.
    """
    last: Rule | None = None
    for rule in rules:
        if _matches(rule, tool, resource):
            last = rule
    if last is not None:
        return Decision(last.effect, last)
    if neutral_default:
        return Decision("allow", default_reason="no matching rule (neutral)")
    if tool in READ_TOOLS or tool_kind == "read":
        first = (
            resource
            if isinstance(resource, str)
            else (resource[0] if resource else ".")
        )
        if workspace_root is not None and _outside_workspace(first, workspace_root):
            return Decision("deny", default_reason="default — outside workspace")
        return Decision("allow", default_reason="default — read inside workspace")
    if tool == "delegate":
        return Decision("allow", default_reason="default — delegation")
    return Decision("ask", default_reason="no matching rule — default for writes/shell")


_RANK: dict[str, int] = {"allow": 0, "ask": 1, "deny": 2}


def intersect(a: Effect, b: Effect) -> Effect:
    """Most restrictive wins (used for subagent permission intersection)."""
    return a if _RANK[a] >= _RANK[b] else b
