"""Session persistence: one JSON file per session, atomic writes (FR-22..25).

Files live in ``<data_dir>/sessions/<id>.json`` and are replaced atomically
(temp file + rename) so a crash cannot corrupt state. Newer-schema files are
refused untouched (AC-50/E8); older schemas are migrated with a backup (E9).
"""

from __future__ import annotations

import json
import os
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from hernnessy.provider import redact

CURRENT_SCHEMA = 1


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


class SessionSchemaError(Exception):
    def __init__(self, version: int, supported: int) -> None:
        self.version = version
        self.supported = supported
        super().__init__(f"schema v{version} is newer than supported v{supported}")


class SessionCorruptError(Exception):
    pass


def _now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


@dataclass
class Session:
    id: str
    title: str
    created_at: str
    updated_at: str
    profile: str
    model: str
    workspace_root: str
    messages: list[dict] = field(default_factory=list)
    schema_version: int = CURRENT_SCHEMA
    # Transient: old schema this session was migrated from on load (E9 notice).
    migrated_from: int | None = None

    def touch(self) -> None:
        self.updated_at = _now_iso()

    def retitle_from_first_user(self) -> None:
        if self.title != "New session":
            return
        for m in self.messages:
            if m.get("role") == "user" and (m.get("content") or "").strip():
                text = " ".join(str(m["content"]).split())
                self.title = text[:57] + "…" if len(text) > 60 else text
                return

    def to_dict(self) -> dict:
        return {
            "schema_version": self.schema_version,
            "id": self.id,
            "title": self.title,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "profile": self.profile,
            "model": self.model,
            "workspace_root": self.workspace_root,
            "messages": self.messages,
        }

    @classmethod
    def from_dict(cls, data: dict) -> Session:
        return cls(
            id=str(data.get("id", "")),
            title=str(data.get("title", "New session")),
            created_at=str(data.get("created_at", "")),
            updated_at=str(data.get("updated_at", "")),
            profile=str(data.get("profile", "")),
            model=str(data.get("model", "")),
            workspace_root=str(data.get("workspace_root", ".")),
            messages=list(data.get("messages") or []),
            schema_version=int(data.get("schema_version", CURRENT_SCHEMA)),
        )


@dataclass(frozen=True)
class SessionEntry:
    id: str
    title: str
    profile: str
    model: str
    message_count: int
    updated_at: str
    schema_version: int
    error: str | None = None  # "corrupt" or "schema vX > supported vY"


class SessionStore:
    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir
        self.root = data_dir / "sessions"
        self.exports_dir = data_dir / "exports"
        self._entries_cache: list[SessionEntry] | None = None

    # -- creation / saving -------------------------------------------------

    def new_session(self, profile: str, model: str, workspace_root: str) -> Session:
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
        now = _now_iso()
        return Session(
            id=f"{stamp}-{uuid.uuid4().hex[:6]}",
            title="New session",
            created_at=now,
            updated_at=now,
            profile=profile,
            model=model,
            workspace_root=workspace_root,
        )

    def _path(self, session_id: str) -> Path:
        if (
            not session_id
            or "/" in session_id
            or "\\" in session_id
            or session_id in {".", ".."}
        ):
            raise SessionCorruptError(f"invalid session id: {session_id!r}")
        return self.root / f"{session_id}.json"

    def save(self, session: Session) -> None:
        session.touch()
        self.root.mkdir(parents=True, exist_ok=True)
        target = self._path(session.id)
        text = json.dumps(session.to_dict(), ensure_ascii=False, indent=1)
        tmp = self.root / f".{session.id}.tmp"
        with tmp.open("w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        tmp.replace(target)
        _fsync_dir(self.root)
        self._entries_cache = None

    # -- loading -----------------------------------------------------------

    def load(self, session_id: str) -> Session:
        path = self._path(session_id)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as e:
            raise SessionCorruptError(str(e)) from e
        if not isinstance(data, dict):
            raise SessionCorruptError("session file is not a JSON object")
        try:
            version = int(data.get("schema_version", CURRENT_SCHEMA))
        except (TypeError, ValueError) as e:
            raise SessionCorruptError(
                f"invalid schema_version: {data.get('schema_version')!r}"
            ) from e
        if version > CURRENT_SCHEMA:
            raise SessionSchemaError(version, CURRENT_SCHEMA)
        session = Session.from_dict(data)
        if version < CURRENT_SCHEMA:
            backup = self.root / f"{session_id}.json.v{version}.bak"
            if not backup.exists():
                backup.write_bytes(path.read_bytes())
            session.schema_version = CURRENT_SCHEMA
            session.migrated_from = version
        return session

    def list_entries(self) -> list[SessionEntry]:
        if self._entries_cache is not None:
            return list(self._entries_cache)
        entries = self._scan_entries()
        self._entries_cache = entries
        return list(entries)

    def _scan_entries(self) -> list[SessionEntry]:
        if not self.root.is_dir():
            return []
        entries: list[SessionEntry] = []
        for path in self.root.glob("*.json"):
            sid = path.stem
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(data, dict):
                    raise TypeError("not an object")
                version = int(data.get("schema_version", CURRENT_SCHEMA))
                entries.append(
                    SessionEntry(
                        id=str(data.get("id", sid)),
                        title=str(data.get("title", "New session")),
                        profile=str(data.get("profile", "")),
                        model=str(data.get("model", "")),
                        message_count=len(data.get("messages") or []),
                        updated_at=str(data.get("updated_at", "")),
                        schema_version=version,
                        error=(
                            f"schema v{version} > supported v{CURRENT_SCHEMA}"
                            if version > CURRENT_SCHEMA
                            else None
                        ),
                    )
                )
            except OSError, json.JSONDecodeError, TypeError, ValueError:
                entries.append(
                    SessionEntry(
                        id=sid,
                        title=sid,
                        profile="",
                        model="",
                        message_count=0,
                        updated_at="",
                        schema_version=0,
                        error="corrupt",
                    )
                )
        good = sorted(
            (e for e in entries if e.error is None),
            key=lambda e: e.updated_at,
            reverse=True,
        )
        return good + [e for e in entries if e.error is not None]

    def most_recent(self) -> Session | None:
        """Newest loadable session (newer/corrupt files are skipped)."""
        for entry in self.list_entries():
            try:
                return self.load(entry.id)
            except SessionSchemaError, SessionCorruptError:
                continue
        return None

    def delete(self, session_id: str) -> None:
        self._path(session_id).unlink(missing_ok=True)
        self._entries_cache = None

    # -- export (FR-25/AC-51) ----------------------------------------------

    def export(
        self, session: Session, fmt: str, *, redact_secrets: list[str] | None = None
    ) -> Path:
        self.exports_dir.mkdir(parents=True, exist_ok=True)
        if fmt == "jsonl":
            path = self.exports_dir / f"{session.id}.jsonl"
            lines = [json.dumps(m, ensure_ascii=False) for m in session.messages]
            if redact_secrets:
                lines = [redact(line, *redact_secrets) for line in lines]
            path.write_text(
                "\n".join(lines) + ("\n" if lines else ""), encoding="utf-8"
            )
            return path
        path = self.exports_dir / f"{session.id}.md"
        text = self._to_markdown(session)
        if redact_secrets:
            text = redact(text, *redact_secrets)
        path.write_text(text, encoding="utf-8")
        return path

    @staticmethod
    def _to_markdown(session: Session) -> str:
        out = [
            f"# {session.title}",
            "",
            (
                f"Session {session.id} · {session.profile}/{session.model} · "
                f"schema v{session.schema_version}"
            ),
            "",
        ]
        for m in session.messages:
            role = m.get("role", "")
            if role == "user":
                out += ["## you", "", str(m.get("content", "")), ""]
            elif role == "assistant":
                out += ["## assistant", "", str(m.get("content", "")), ""]
                for call in m.get("tool_calls") or []:
                    args = call.get("arguments", "")
                    if len(str(args)) > 500:
                        args = str(args)[:500] + "…"
                    out += [
                        f"### tool call · {call.get('name', '')}",
                        "",
                        f"```\n{args}\n```",
                        "",
                    ]
            elif role == "tool":
                status = m.get("status") or "done"
                out += [
                    f"## tool · {m.get('name', '')} ({status})",
                    "",
                    "```",
                    str(m.get("content", "")),
                    "```",
                    "",
                ]
        return "\n".join(out)
