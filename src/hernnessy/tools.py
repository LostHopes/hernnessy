"""Built-in tools (FR-8..FR-14): read/write/edit/shell/list/glob/grep.

File tools are workspace-scoped (path/symlink escapes refused unless policy
explicitly allows outside access — FR-14). All output is deterministically
truncated with an explicit marker (FR-13).
"""

from __future__ import annotations

import asyncio
import os
import re
import signal
import tempfile
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path

EmitChunk = Callable[[str], None]

SKIP_DIRS = frozenset({".git", ".venv", "__pycache__", "node_modules"})
_MAX_GREP_FILE_BYTES = 1_000_000
_MAX_ENTRIES = 500


class ToolError(Exception):
    """Tool failure returned to the model as an error result (AC-19)."""


@dataclass
class ToolContext:
    workspace_root: Path
    output_chars: int = 30000
    allow_outside: bool = False


Handler = Callable[[ToolContext, dict, EmitChunk | None], Awaitable[str] | str]


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    parameters: dict
    kind: str  # read | mutate | shell
    handler: Handler


def truncate_output(text: str, limit: int) -> str:
    """Head+tail truncation with an explicit omitted-size marker (FR-13)."""
    if len(text) <= limit:
        return text
    marker_template = "\n… truncated: {:,} more characters omitted …\n"
    approx = len(marker_template.format(len(text)))
    budget = max(limit - approx, 0)
    head_len = int(budget * 0.7)
    tail_len = budget - head_len
    omitted = len(text) - budget
    head = text[:head_len]
    tail = text[len(text) - tail_len :] if tail_len else ""
    return head + marker_template.format(omitted) + tail


def resolve_inside(ctx: ToolContext, path_str: str) -> Path:
    raw = Path(path_str)
    candidate = raw if raw.is_absolute() else ctx.workspace_root / raw
    resolved = candidate.resolve()
    if not ctx.allow_outside:
        try:
            resolved.relative_to(ctx.workspace_root.resolve())
        except ValueError:
            raise ToolError(f"path outside workspace: {path_str}") from None
    return resolved


def _req_str(args: dict, key: str) -> str:
    value = args.get(key)
    if not isinstance(value, str) or value == "":
        raise ToolError(f"missing or non-string argument: {key}")
    return value


def _opt_str(args: dict, key: str, default: str) -> str:
    value = args.get(key, default)
    if not isinstance(value, str):
        raise ToolError(f"argument {key} must be a string")
    return value


def _opt_int(args: dict, key: str, default: int) -> int:
    value = args.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ToolError(f"argument {key} must be an integer")
    return value


def _fsync_dir(directory: Path) -> None:
    try:
        fd = os.open(directory, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp"
    )
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        if path.exists():
            try:
                os.chmod(tmp, path.stat().st_mode)
            except OSError:
                pass
        os.replace(tmp, path)
    except BaseException:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    _fsync_dir(path.parent)


def _kill_tree(proc: asyncio.subprocess.Process) -> None:
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError, PermissionError:
        try:
            proc.kill()
        except ProcessLookupError:
            pass


def _read_file(ctx: ToolContext, args: dict, emit: EmitChunk | None) -> str:
    path_str = _req_str(args, "path")
    offset = max(_opt_int(args, "offset", 1), 1)
    limit = max(_opt_int(args, "limit", 2000), 1)
    resolved = resolve_inside(ctx, path_str)
    numbered: list[str] = []
    total = 0
    try:
        with resolved.open(encoding="utf-8", errors="replace") as fh:
            for lineno, line in enumerate(fh, 1):
                total = lineno
                if offset <= lineno < offset + limit:
                    numbered.append(f"{lineno}: {line.rstrip(chr(10))}")
    except OSError as e:
        raise ToolError(f"cannot read {path_str}: {e}") from e
    remaining = total - (offset - 1 + limit)
    if remaining > 0:
        numbered.append(f"… truncated: {remaining} more lines omitted")
    return truncate_output("\n".join(numbered), ctx.output_chars)


def _write_file(ctx: ToolContext, args: dict, emit: EmitChunk | None) -> str:
    path_str = _req_str(args, "path")
    content = args.get("content")
    if not isinstance(content, str):
        raise ToolError("missing or non-string argument: content")
    resolved = resolve_inside(ctx, path_str)
    data = content.encode("utf-8")
    try:
        _atomic_write_bytes(resolved, data)
    except OSError as e:
        raise ToolError(f"cannot write {path_str}: {e}") from e
    line_count = content.count("\n") + (
        1 if content and not content.endswith("\n") else 0
    )
    return f"wrote {path_str} ({len(data)} bytes, {line_count} lines)"


def _edit_file(ctx: ToolContext, args: dict, emit: EmitChunk | None) -> str:
    path_str = _req_str(args, "path")
    old = _req_str(args, "old")
    new = args.get("new")
    if not isinstance(new, str):
        raise ToolError("missing or non-string argument: new")
    resolved = resolve_inside(ctx, path_str)
    try:
        raw = resolved.read_bytes()
    except OSError as e:
        raise ToolError(f"cannot read {path_str}: {e}") from e
    needle = old.encode("utf-8")
    count = raw.count(needle)
    if count == 0:
        raise ToolError(f"old string not found in {path_str}")
    if count > 1:
        raise ToolError(
            f"old string occurs {count} times in {path_str}; make it unique"
        )
    try:
        _atomic_write_bytes(resolved, raw.replace(needle, new.encode("utf-8"), 1))
    except OSError as e:
        raise ToolError(f"cannot write {path_str}: {e}") from e
    return f"edited {path_str} (1 replacement)"


async def _shell(ctx: ToolContext, args: dict, emit: EmitChunk | None) -> str:
    command = _req_str(args, "command")
    timeout = _opt_int(args, "timeout", 120)
    proc = await asyncio.create_subprocess_shell(
        command,
        cwd=str(ctx.workspace_root),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        start_new_session=True,
    )

    async def pump(stream: asyncio.StreamReader | None, chunks: list[bytes]) -> None:
        if stream is None:
            return
        async for raw in stream:
            chunks.append(raw)
            if emit is not None:
                emit(raw.decode("utf-8", "replace"))

    out_chunks: list[bytes] = []
    err_chunks: list[bytes] = []
    pumps = [
        asyncio.create_task(pump(proc.stdout, out_chunks)),
        asyncio.create_task(pump(proc.stderr, err_chunks)),
    ]
    try:
        await asyncio.wait_for(proc.wait(), timeout=timeout)
    except TimeoutError:
        _kill_tree(proc)
        await proc.wait()
        for t in pumps:
            t.cancel()
        raise ToolError(f"command timed out after {timeout}s") from None
    except asyncio.CancelledError:
        _kill_tree(proc)
        await proc.wait()
        for t in pumps:
            t.cancel()
        raise
    await asyncio.gather(*pumps, return_exceptions=True)
    out = b"".join(out_chunks).decode("utf-8", "replace")
    err = b"".join(err_chunks).decode("utf-8", "replace")
    result = f"$ {command}\nexit {proc.returncode}\n{out}"
    if err:
        result += f"\n[stderr]\n{err}"
    rendered = truncate_output(result, ctx.output_chars)
    if proc.returncode != 0:
        raise ToolError(rendered)
    return rendered


def _list_dir(ctx: ToolContext, args: dict, emit: EmitChunk | None) -> str:
    path_str = _opt_str(args, "path", ".")
    resolved = resolve_inside(ctx, path_str)
    if not resolved.is_dir():
        raise ToolError(f"not a directory: {path_str}")
    try:
        entries = sorted(
            resolved.iterdir(),
            key=lambda p: (not p.is_dir(), p.name.lower()),
        )
    except OSError as e:
        raise ToolError(f"cannot list {path_str}: {e}") from e
    lines = [(e.name + "/") if e.is_dir() else e.name for e in entries[:_MAX_ENTRIES]]
    if len(entries) > _MAX_ENTRIES:
        lines.append(f"… and {len(entries) - _MAX_ENTRIES} more entries")
    return truncate_output("\n".join(lines), ctx.output_chars)


def _relative(ctx: ToolContext, path: Path) -> str:
    try:
        return str(path.resolve().relative_to(ctx.workspace_root.resolve()))
    except ValueError:
        return str(path)


def _glob(ctx: ToolContext, args: dict, emit: EmitChunk | None) -> str:
    pattern = _req_str(args, "pattern")
    base_str = _opt_str(args, "path", ".")
    base = resolve_inside(ctx, base_str)
    try:
        matches = sorted(base.glob(pattern))
    except (OSError, ValueError) as e:
        raise ToolError(f"invalid glob pattern {pattern!r}: {e}") from e
    kept: list[Path] = []
    skipped = 0
    for m in matches:
        drop = any(part in SKIP_DIRS for part in m.parts)
        if not drop and not ctx.allow_outside:
            try:
                m.resolve().relative_to(ctx.workspace_root.resolve())
            except ValueError:
                drop = True
        if drop:
            skipped += 1
            continue
        kept.append(m)
    lines = [_relative(ctx, m) for m in kept[:_MAX_ENTRIES]]
    if len(kept) > _MAX_ENTRIES:
        lines.append(f"… and {len(kept) - _MAX_ENTRIES} more matches")
    if skipped:
        lines.append(f"… ({skipped} matches in excluded directories omitted)")
    return truncate_output("\n".join(lines), ctx.output_chars)


def _grep(ctx: ToolContext, args: dict, emit: EmitChunk | None) -> str:
    pattern = _req_str(args, "pattern")
    base_str = _opt_str(args, "path", ".")
    base = resolve_inside(ctx, base_str)
    try:
        regex = re.compile(pattern)
    except re.error as e:
        raise ToolError(f"invalid regex {pattern!r}: {e}") from e
    files = [base] if base.is_file() else sorted(base.rglob("*"))
    hits: list[str] = []
    skipped = 0
    for f in files:
        if not f.is_file():
            continue
        if any(part in SKIP_DIRS for part in f.parts):
            skipped += 1
            continue
        try:
            if f.stat().st_size > _MAX_GREP_FILE_BYTES:
                skipped += 1
                continue
            raw = f.read_bytes()
        except OSError:
            skipped += 1
            continue
        if b"\x00" in raw[:4096]:
            skipped += 1
            continue
        text = raw.decode("utf-8", "ignore")
        for lineno, line in enumerate(text.splitlines(), 1):
            if regex.search(line):
                hits.append(f"{_relative(ctx, f)}:{lineno}:{line.strip()[:200]}")
                if len(hits) >= _MAX_ENTRIES:
                    break
        if len(hits) >= _MAX_ENTRIES:
            break
    if len(hits) >= _MAX_ENTRIES:
        hits.append("… truncated: more matches omitted")
    if skipped:
        hits.append(f"… ({skipped} files skipped: binary, oversized, or excluded)")
    return truncate_output("\n".join(hits) or "(no matches)", ctx.output_chars)


def tool_summary(name: str, args: dict) -> str:
    """One-line tool summary for transcript block titles (§3.3.1)."""
    if name == "shell":
        text = str(args.get("command", ""))
    elif name in ("read_file", "write_file", "edit_file", "list_dir"):
        text = str(args.get("path", "."))
    elif name == "glob":
        text = str(args.get("pattern", ""))
    elif name == "delegate":
        text = str(args.get("agent", ""))
    elif name == "grep":
        text = f"{args.get('pattern', '')} in {args.get('path', '.')}"
    else:
        text = name
    text = " ".join(text.split())
    return text[:59] + "…" if len(text) > 60 else text


def _schema(properties: dict, required: list[str]) -> dict:
    return {
        "type": "object",
        "properties": properties,
        "required": required,
        "additionalProperties": False,
    }


def default_tools() -> dict[str, Tool]:
    tools = [
        Tool(
            name="read_file",
            description="Read a text file inside the workspace, with line numbers.",
            parameters=_schema(
                {
                    "path": {"type": "string"},
                    "offset": {"type": "integer", "default": 1},
                    "limit": {"type": "integer", "default": 2000},
                },
                ["path"],
            ),
            kind="read",
            handler=_read_file,
        ),
        Tool(
            name="write_file",
            description="Write (create or overwrite) a text file inside the workspace.",
            parameters=_schema(
                {
                    "path": {"type": "string"},
                    "content": {"type": "string"},
                },
                ["path", "content"],
            ),
            kind="mutate",
            handler=_write_file,
        ),
        Tool(
            name="edit_file",
            description=(
                "Replace an exact, unique string in a file. "
                "old must occur exactly once."
            ),
            parameters=_schema(
                {
                    "path": {"type": "string"},
                    "old": {"type": "string"},
                    "new": {"type": "string"},
                },
                ["path", "old", "new"],
            ),
            kind="mutate",
            handler=_edit_file,
        ),
        Tool(
            name="shell",
            description="Run a shell command in the workspace root; returns combined output.",
            parameters=_schema(
                {
                    "command": {"type": "string"},
                    "timeout": {"type": "integer", "default": 120},
                },
                ["command"],
            ),
            kind="shell",
            handler=_shell,
        ),
        Tool(
            name="list_dir",
            description="List a directory (names only, directories first).",
            parameters=_schema({"path": {"type": "string", "default": "."}}, []),
            kind="read",
            handler=_list_dir,
        ),
        Tool(
            name="glob",
            description="Find files matching a glob pattern relative to the workspace.",
            parameters=_schema(
                {
                    "pattern": {"type": "string"},
                    "path": {"type": "string", "default": "."},
                },
                ["pattern"],
            ),
            kind="read",
            handler=_glob,
        ),
        Tool(
            name="grep",
            description="Regex-search file contents; returns path:line:match lines.",
            parameters=_schema(
                {
                    "pattern": {"type": "string"},
                    "path": {"type": "string", "default": "."},
                },
                ["pattern"],
            ),
            kind="read",
            handler=_grep,
        ),
    ]
    return {t.name: t for t in tools}


def tool_schemas(tools: dict[str, Tool], enabled: dict[str, bool]) -> list[dict]:
    return [
        {
            "type": "function",
            "function": {
                "name": t.name,
                "description": t.description,
                "parameters": t.parameters,
            },
        }
        for t in tools.values()
        if enabled.get(t.name, True)
    ]
