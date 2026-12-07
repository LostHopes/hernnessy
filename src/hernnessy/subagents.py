"""Subagent definitions: Markdown + YAML frontmatter in ``.hernnessy/agents/``.

Same format family as this repo's ``.opencode/agents/*.md`` prior art, but
Hernnessy-owned files and permission semantics (D10 — OpenCode files are not
imported). Frontmatter is a documented subset parsed without a YAML
dependency: scalar keys plus a ``permissions:`` list of action/resource/
effect maps. The body is the child system prompt.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from hernnessy.permissions import Rule


@dataclass(frozen=True)
class SubagentDef:
    name: str
    description: str
    model: str | None
    system_prompt: str
    rules: tuple[Rule, ...] = ()
    tools: tuple[str, ...] | None = None


KNOWN_TOOLS = frozenset(
    {"read_file", "write_file", "edit_file", "shell", "list_dir", "glob", "grep"}
)


def _unquote(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
        return value[1:-1]
    return value


def _parse_kv(line: str) -> tuple[str, str] | None:
    if ":" not in line:
        return None
    key, _, rest = line.partition(":")
    return key.strip(), _unquote(rest)


def parse_definition(text: str, filename: str) -> SubagentDef:
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        raise ValueError("missing opening frontmatter fence (---)")
    end = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)
    if end is None:
        raise ValueError("missing closing frontmatter fence (---)")

    scalars: dict[str, str] = {}
    items: list[dict[str, str]] = []
    in_permissions = False
    current: dict[str, str] | None = None
    for raw in lines[1:end]:
        if not raw.strip():
            continue
        stripped = raw.strip()
        if not raw[0].isspace() and stripped == "permissions:":
            in_permissions = True
            current = None
            continue
        if in_permissions and stripped.startswith("- "):
            current = {}
            items.append(current)
            kv = _parse_kv(stripped[2:])
            if kv:
                current[kv[0]] = kv[1]
            continue
        if in_permissions and current is not None and raw[0].isspace():
            kv = _parse_kv(stripped)
            if kv:
                current[kv[0]] = kv[1]
            continue
        in_permissions = False
        kv = _parse_kv(stripped)
        if kv:
            scalars[kv[0]] = kv[1]

    rules: list[Rule] = []
    for i, item in enumerate(items):
        effect = item.get("effect", "")
        if effect not in ("allow", "deny", "ask"):
            raise ValueError(
                f"permissions[{i}]: effect must be allow|deny|ask (got {effect!r})"
            )
        if "resource" not in item:
            raise ValueError(f"permissions[{i}]: missing resource")
        rules.append(
            Rule(
                action=item.get("action", "*"),
                resource=item.get("resource", "*"),
                effect=effect,
                source="definition",
                scope="project",
            )
        )

    tools_raw = scalars.get("tools", "")
    tools: tuple[str, ...] | None = None
    if tools_raw and tools_raw.strip().lower() != "all":
        names = [n.strip() for n in tools_raw.split(",") if n.strip()]
        bad = [n for n in names if n not in KNOWN_TOOLS]
        if bad:
            raise ValueError(f"tools: unknown tool(s): {', '.join(bad)}")
        tools = tuple(names)

    body = "\n".join(lines[end + 1 :]).strip()
    if not body:
        raise ValueError("empty system prompt (body after frontmatter)")
    stem = Path(filename).stem
    return SubagentDef(
        name=scalars.get("name") or stem,
        description=scalars.get("description", ""),
        model=scalars.get("model") or None,
        system_prompt=body,
        rules=tuple(rules),
        tools=tools,
    )


def load_definitions(agents_dir: Path) -> tuple[dict[str, SubagentDef], list[str]]:
    """Load ``*.md`` definitions; returns (defs by name, error strings)."""
    defs: dict[str, SubagentDef] = {}
    errors: list[str] = []
    if not agents_dir.is_dir():
        return defs, errors
    for path in sorted(agents_dir.glob("*.md")):
        try:
            definition = parse_definition(path.read_text(encoding="utf-8"), path.name)
        except (OSError, ValueError) as e:
            errors.append(f"{path.name}: {e}")
            continue
        if definition.name in defs:
            errors.append(f"{path.name}: duplicate subagent name '{definition.name}'")
            continue
        defs[definition.name] = definition
    return defs, errors
