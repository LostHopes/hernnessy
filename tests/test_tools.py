"""Tool registry behavior tests (FR-8..FR-14)."""

import asyncio
import inspect
import os
from collections.abc import Awaitable
from pathlib import Path
from typing import cast

import pytest

from hernnessy.tools import ToolContext, ToolError, default_tools, truncate_output


def run[T](result: Awaitable[T] | T) -> T:
    if inspect.isawaitable(result):
        return asyncio.run(cast(Awaitable[T], result))
    return result


def test_read_file_inside(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("hello\nworld\n", encoding="utf-8")
    ctx = ToolContext(workspace_root=tmp_path)
    out = default_tools()["read_file"].handler(ctx, {"path": "a.txt"}, None)
    assert isinstance(out, str)
    assert "1: hello" in out
    assert "2: world" in out


def test_read_outside_refused_without_allow_flag(tmp_path: Path) -> None:
    outside = tmp_path.parent / "outside.txt"
    outside.write_text("secret\n", encoding="utf-8")
    ctx = ToolContext(workspace_root=tmp_path / "ws")
    (tmp_path / "ws").mkdir()
    with pytest.raises(ToolError, match="outside workspace"):
        default_tools()["read_file"].handler(ctx, {"path": str(outside)}, None)


def test_read_outside_allowed_with_flag(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("secret\n", encoding="utf-8")
    ctx = ToolContext(workspace_root=ws, allow_outside=True)
    out = default_tools()["read_file"].handler(ctx, {"path": str(outside)}, None)
    assert isinstance(out, str)
    assert "secret" in out


def test_edit_exactly_once(tmp_path: Path) -> None:
    target = tmp_path / "a.txt"
    target.write_text("one two one\n", encoding="utf-8")
    ctx = ToolContext(workspace_root=tmp_path)
    edit = default_tools()["edit_file"].handler
    with pytest.raises(ToolError, match="occurs 2 times"):
        edit(ctx, {"path": "a.txt", "old": "one", "new": "1"}, None)
    with pytest.raises(ToolError, match="not found"):
        edit(ctx, {"path": "a.txt", "old": "three", "new": "3"}, None)
    out = edit(ctx, {"path": "a.txt", "old": "two", "new": "2"}, None)
    assert isinstance(out, str)
    assert target.read_text(encoding="utf-8") == "one 2 one\n"


def test_edit_preserves_non_utf8_bytes(tmp_path: Path) -> None:
    target = tmp_path / "latin.txt"
    target.write_bytes(b"caf\xe9 one\n")
    ctx = ToolContext(workspace_root=tmp_path)
    default_tools()["edit_file"].handler(
        ctx, {"path": "latin.txt", "old": "one", "new": "1"}, None
    )
    assert target.read_bytes() == b"caf\xe9 1\n"


def test_write_atomic_no_tmp_left(tmp_path: Path) -> None:
    ctx = ToolContext(workspace_root=tmp_path)
    default_tools()["write_file"].handler(
        ctx, {"path": "a.txt", "content": "payload"}, None
    )
    leftovers = [name for name in os.listdir(tmp_path) if name.endswith(".tmp")]
    assert leftovers == []
    assert (tmp_path / "a.txt").read_text(encoding="utf-8") == "payload"


def test_write_glob_and_grep(tmp_path: Path) -> None:
    sub = tmp_path / "docs"
    sub.mkdir()
    (sub / "note.txt").write_text("alpha beta\n", encoding="utf-8")
    ctx = ToolContext(workspace_root=tmp_path)
    tools = default_tools()
    out = tools["write_file"].handler(
        ctx, {"path": "docs/new.txt", "content": "x\n"}, None
    )
    assert isinstance(out, str)
    glob_out = tools["glob"].handler(ctx, {"pattern": "**/*.txt"}, None)
    assert isinstance(glob_out, str)
    assert "docs/note.txt" in glob_out
    grep_out = tools["grep"].handler(ctx, {"pattern": "beta"}, None)
    assert isinstance(grep_out, str)
    assert "docs/note.txt:1:" in grep_out


def test_shell_echo(tmp_path: Path) -> None:
    ctx = ToolContext(workspace_root=tmp_path)
    out = run(default_tools()["shell"].handler(ctx, {"command": "echo hello"}, None))
    assert isinstance(out, str)
    assert "hello" in out
    assert "exit 0" in out


def test_shell_nonzero_exit_is_error(tmp_path: Path) -> None:
    ctx = ToolContext(workspace_root=tmp_path)
    with pytest.raises(ToolError, match="exit 3"):
        run(default_tools()["shell"].handler(ctx, {"command": "exit 3"}, None))


def test_shell_timeout_kills_process_tree(tmp_path: Path) -> None:
    ctx = ToolContext(workspace_root=tmp_path)
    command = "sh -c 'sleep 30 & echo $! > child.pid; wait'"
    with pytest.raises(ToolError, match="timed out"):
        run(
            default_tools()["shell"].handler(
                ctx, {"command": command, "timeout": 1}, None
            )
        )
    pid = int((tmp_path / "child.pid").read_text(encoding="utf-8").strip())
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


def test_truncate_marker() -> None:
    text = "x" * 5000
    out = truncate_output(text, 1000)
    assert len(out) <= 1000
    assert "truncated" in out
