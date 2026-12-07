"""Permission policy tests (FR-15/FR-16)."""

from pathlib import Path

from hernnessy.permissions import Decision, Rule, describe, evaluate, intersect

WS = Path("/ws")


def test_last_match_wins() -> None:
    rules = [
        Rule("shell", "*", "allow"),
        Rule("shell", "rm *", "deny"),
    ]
    assert evaluate("shell", "rm -rf x", rules).effect == "deny"
    assert evaluate("shell", "ls", rules).effect == "allow"
    assert evaluate("shell", "rm -rf x", list(reversed(rules))).effect == "allow"


def test_default_read_inside_workspace_allowed() -> None:
    d = evaluate("read_file", "src/a.py", [], workspace_root=WS)
    assert d.effect == "allow"
    assert d.rule is None


def test_default_read_outside_workspace_denied() -> None:
    assert (
        evaluate("read_file", "../etc/passwd", [], workspace_root=WS).effect == "deny"
    )
    assert evaluate("read_file", "/etc/passwd", [], workspace_root=WS).effect == "deny"


def test_explicit_allow_outside() -> None:
    rules = [Rule("read_file", "/etc/*", "allow", source="config")]
    d = evaluate("read_file", "/etc/hosts", rules, workspace_root=WS)
    assert d.effect == "allow"
    assert d.from_rule


def test_default_writes_and_shell_ask() -> None:
    assert evaluate("write_file", "a.py", [], workspace_root=WS).effect == "ask"
    assert evaluate("edit_file", "a.py", [], workspace_root=WS).effect == "ask"
    assert evaluate("shell", "ls", [], workspace_root=WS).effect == "ask"


def test_default_delegate_allowed() -> None:
    assert evaluate("delegate", "scout", [], workspace_root=WS).effect == "allow"


def test_describe_names_deciding_rule() -> None:
    rules = [Rule("shell", "git *", "allow", source="remembered")]
    text = describe(evaluate("shell", "git status", rules))
    assert "remembered" in text
    assert "git *" in text


def test_intersect_most_restrictive() -> None:
    assert intersect("allow", "allow") == "allow"
    assert intersect("allow", "ask") == "ask"
    assert intersect("ask", "deny") == "deny"
    assert intersect("deny", "allow") == "deny"


def test_decision_default_reason_label() -> None:
    d = evaluate("shell", "ls", [])
    assert isinstance(d, Decision)
    assert "default" in describe(d)
