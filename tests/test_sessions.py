"""Session store tests: persistence, schema handling, export (FR-22..25)."""

import json
from pathlib import Path

import pytest

from hernnessy.sessions import (
    SessionCorruptError,
    SessionSchemaError,
    SessionStore,
)


def _store(tmp_path: Path) -> SessionStore:
    return SessionStore(tmp_path / "data")


def test_save_load_roundtrip_and_atomic(tmp_path: Path) -> None:
    store = _store(tmp_path)
    session = store.new_session("test", "fake-1", str(tmp_path))
    session.messages = [
        {"role": "user", "content": "hello"},
        {"role": "assistant", "content": "hi there"},
    ]
    session.retitle_from_first_user()
    store.save(session)
    loaded = store.load(session.id)
    assert loaded.title == "hello"
    assert loaded.messages[1]["content"] == "hi there"
    leftovers = list(store.root.glob(".*.tmp"))
    assert leftovers == []


def test_list_entries_order_and_delete(tmp_path: Path) -> None:
    store = _store(tmp_path)
    first = store.new_session("p", "m", ".")
    store.save(first)
    second = store.new_session("p", "m", ".")
    store.save(second)
    # Force distinct updated_at ordering regardless of clock granularity.
    path = store._path(first.id)
    data = json.loads(path.read_text(encoding="utf-8"))
    data["updated_at"] = "2020-01-01T00:00:00+00:00"
    path.write_text(json.dumps(data), encoding="utf-8")
    entries = store.list_entries()
    assert [e.id for e in entries] == [second.id, first.id]
    store.delete(second.id)
    assert [e.id for e in store.list_entries()] == [first.id]
    with pytest.raises(SessionCorruptError):
        store.load(second.id)


def test_newer_schema_refused_and_listed(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.root.mkdir(parents=True)
    payload = {
        "schema_version": 99,
        "id": "future",
        "title": "From tomorrow",
        "created_at": "2026-01-01T00:00:00+00:00",
        "updated_at": "2026-01-01T00:00:00+00:00",
        "profile": "p",
        "model": "m",
        "workspace_root": ".",
        "messages": [],
    }
    (store.root / "future.json").write_text(json.dumps(payload), encoding="utf-8")
    entries = store.list_entries()
    assert entries[0].error is not None and "v99" in entries[0].error
    with pytest.raises(SessionSchemaError):
        store.load("future")
    # File untouched by the refused load.
    assert (
        json.loads((store.root / "future.json").read_text(encoding="utf-8"))[
            "schema_version"
        ]
        == 99
    )


def test_older_schema_migrates_with_backup(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.root.mkdir(parents=True)
    payload = {
        "schema_version": 0,
        "id": "old",
        "title": "Legacy",
        "created_at": "2025-01-01T00:00:00+00:00",
        "updated_at": "2025-01-01T00:00:00+00:00",
        "profile": "p",
        "model": "m",
        "workspace_root": ".",
        "messages": [],
    }
    (store.root / "old.json").write_text(json.dumps(payload), encoding="utf-8")
    session = store.load("old")
    assert session.migrated_from == 0
    assert session.schema_version == 1
    assert (store.root / "old.json.v0.bak").exists()


def test_corrupt_file_listed_as_error(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.root.mkdir(parents=True)
    (store.root / "broken.json").write_text("not json", encoding="utf-8")
    entries = store.list_entries()
    assert entries[0].error == "corrupt"


def test_export_markdown_and_jsonl_overwrite(tmp_path: Path) -> None:
    store = _store(tmp_path)
    session = store.new_session("p", "m", ".")
    session.title = "Export me"
    session.messages = [
        {"role": "user", "content": "question"},
        {"role": "assistant", "content": "answer"},
    ]
    md = store.export(session, "md")
    assert md.exists()
    assert "Export me" in md.read_text(encoding="utf-8")
    again = store.export(session, "md")
    assert again == md
    jsonl = store.export(session, "jsonl")
    lines = jsonl.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 2
    assert json.loads(lines[0])["content"] == "question"
