"""Hernnessy configuration: TOML settings, precedence, remembered rules.

Precedence: project (``<cwd>/.hernnessy/config.toml``) > global
(``~/.config/hernnessy/config.toml``) > built-in defaults (FR-33/AC-65).
Invalid config refuses to start (AC-66, E2) — see :class:`ConfigError`.

Remembered "always allow" rules live per project in
``<cwd>/.hernnessy/permissions.toml`` (D5/AC-35), never global.
"""

from __future__ import annotations

import copy
import json
import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from hernnessy.permissions import Rule

_PROVIDER_FIELDS = (
    "base_url",
    "model",
    "api_key_env",
    "timeout",
    "retries",
    "context_limit",
)


class ConfigError(Exception):
    """Invalid config file; the app refuses to start (E2 copy shape)."""

    def __init__(self, path: Path, key: str, expected: str, got: object) -> None:
        self.path = path
        self.key = key
        self.expected = expected
        self.got = got
        super().__init__(
            f"invalid config in {path}: {key}: expected {expected} (got {got!r})"
        )


def xdg_config_home() -> Path:
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")


def xdg_data_home() -> Path:
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")


def global_config_path() -> Path:
    return xdg_config_home() / "hernnessy" / "config.toml"


def default_data_dir() -> Path:
    return xdg_data_home() / "hernnessy"


@dataclass
class ProviderProfile:
    name: str
    base_url: str = ""
    model: str = ""
    api_key_env: str = ""
    timeout: float = 120.0
    retries: int = 3
    context_limit: int | None = None


@dataclass
class Settings:
    providers: dict[str, ProviderProfile] = field(default_factory=dict)
    active_profile: str | None = None
    theme: str = "textual-dark"
    reduce_motion: bool = False
    debug_default: bool = False
    workspace_root: str = "."
    data_dir: str | None = None
    redact_exports: bool = True
    max_iterations: int = 50
    tool_output_chars: int = 30000
    subagent_concurrency: int = 4
    subagent_max_iterations: int = 20
    enabled_tools: dict[str, bool] = field(default_factory=dict)

    def active(self) -> ProviderProfile | None:
        if self.active_profile is not None:
            profile = self.providers.get(self.active_profile)
            if profile is not None:
                return profile
        return next(iter(self.providers.values()), None)

    def resolved_workspace(self, cwd: Path) -> Path:
        root = Path(self.workspace_root)
        return (root if root.is_absolute() else cwd / root).resolve()

    def resolved_data_dir(self) -> Path:
        if self.data_dir:
            p = Path(self.data_dir).expanduser()
            return p if p.is_absolute() else Path.cwd() / p
        return default_data_dir()


@dataclass
class LoadedSettings:
    settings: Settings
    sources: dict[str, str]  # top-level/profile key -> project | global | default
    global_path: Path
    project_path: Path
    project_dir: Path  # <cwd>/.hernnessy (this run's project dir)
    global_rules: list[Rule] = field(default_factory=list)
    project_rules: list[Rule] = field(default_factory=list)
    remembered_rules: list[Rule] = field(default_factory=list)
    global_raw: dict = field(default_factory=dict)
    project_raw: dict = field(default_factory=dict)

    @property
    def agents_dir(self) -> Path:
        return self.project_dir / "agents"

    @property
    def permissions_path(self) -> Path:
        return self.project_dir / "permissions.toml"

    @property
    def effective_rules(self) -> list[Rule]:
        """Global config -> project config -> remembered (last match wins)."""
        return [*self.global_rules, *self.project_rules, *self.remembered_rules]

    def effective_config_lines(self) -> list[str]:
        s = self.settings
        values: dict[str, object] = {
            "active_profile": s.active_profile or "",
            "theme": s.theme,
            "reduce_motion": s.reduce_motion,
            "debug_default": s.debug_default,
            "redact_exports": s.redact_exports,
            "workspace_root": s.workspace_root,
            "data_dir": s.data_dir or str(default_data_dir()),
            "max_iterations": s.max_iterations,
            "tool_output_chars": s.tool_output_chars,
            "subagent_concurrency": s.subagent_concurrency,
            "subagent_max_iterations": s.subagent_max_iterations,
        }
        lines = [
            f"{key} = {value} [{self.sources.get(key, 'default')}]"
            for key, value in values.items()
        ]
        for name, profile in sorted(s.providers.items()):
            src = self.sources.get(f"providers.{name}", "default")
            lines.append(
                f"providers.{name} (model={profile.model}, "
                f"base_url={profile.base_url}, api_key_env={profile.api_key_env}) [{src}]"
            )
        return lines


def _read_toml(path: Path) -> dict:
    if not path.is_file():
        return {}
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(path, "<file>", "valid TOML", str(e)[:120]) from e


def _expect_int(value: object, key: str, path: Path) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(path, key, "integer", value)
    return value


def _expect_str(value: object, key: str, path: Path) -> str:
    if not isinstance(value, str):
        raise ConfigError(path, key, "string", value)
    return value


def _expect_bool(value: object, key: str, path: Path) -> bool:
    if not isinstance(value, bool):
        raise ConfigError(path, key, "boolean", value)
    return value


def _parse_rules(raw: object, source: str, scope: str, path: Path) -> list[Rule]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ConfigError(path, "permissions.rules", "array of tables", raw)
    rules: list[Rule] = []
    for i, item in enumerate(raw):
        if not isinstance(item, dict):
            raise ConfigError(path, f"permissions.rules[{i}]", "table", item)
        if "action" not in item:
            raise ConfigError(path, "action", "non-empty string", "missing")
        if "resource" not in item:
            raise ConfigError(path, "resource", "string", "missing")
        action = _expect_str(item["action"], "action", path)
        resource = _expect_str(item["resource"], "resource", path)
        effect = _expect_str(item.get("effect", ""), "effect", path)
        if not action:
            raise ConfigError(path, "action", "non-empty string", action)
        if effect not in ("allow", "deny", "ask"):
            raise ConfigError(path, "effect", "allow|deny|ask", effect)
        rules.append(
            Rule(
                action=action,
                resource=resource,
                effect=effect,
                source=source,
                scope=scope,
            )
        )
    return rules


def _merge_file(
    settings: Settings, data: dict, source: str, path: Path, sources: dict
) -> None:
    def note(key: str) -> None:
        sources[key] = source

    if "active_profile" in data:
        settings.active_profile = _expect_str(
            data["active_profile"], "active_profile", path
        )
        note("active_profile")
    if "theme" in data:
        settings.theme = _expect_str(data["theme"], "theme", path)
        note("theme")
    if "reduce_motion" in data:
        settings.reduce_motion = _expect_bool(
            data["reduce_motion"], "reduce_motion", path
        )
        note("reduce_motion")
    if "debug_default" in data:
        settings.debug_default = _expect_bool(
            data["debug_default"], "debug_default", path
        )
        note("debug_default")
    if "redact_exports" in data:
        settings.redact_exports = _expect_bool(
            data["redact_exports"], "redact_exports", path
        )
        note("redact_exports")
    if "workspace_root" in data:
        settings.workspace_root = _expect_str(
            data["workspace_root"], "workspace_root", path
        )
        note("workspace_root")
    if "data_dir" in data:
        settings.data_dir = _expect_str(data["data_dir"], "data_dir", path)
        note("data_dir")
    for key in (
        "max_iterations",
        "tool_output_chars",
        "subagent_concurrency",
        "subagent_max_iterations",
    ):
        if key in data:
            setattr(settings, key, _expect_int(data[key], key, path))
            note(key)
    tools = data.get("tools")
    if tools is not None:
        if not isinstance(tools, dict):
            raise ConfigError(path, "tools", "table", tools)
        for tool_name, enabled in tools.items():
            settings.enabled_tools[tool_name] = _expect_bool(
                enabled, f"tools.{tool_name}", path
            )
        note("tools")


def _merged_profiles(
    global_data: dict, project_data: dict, global_path: Path, project_path: Path
) -> tuple[dict[str, ProviderProfile], dict[str, str]]:
    raw: dict[str, dict] = {}
    sources: dict[str, str] = {}
    for data, source, path in (
        (global_data, "global", global_path),
        (project_data, "project", project_path),
    ):
        profiles = data.get("providers")
        if profiles is None:
            continue
        if not isinstance(profiles, dict):
            raise ConfigError(path, "providers", "table", profiles)
        for name, fields in profiles.items():
            if not isinstance(fields, dict):
                raise ConfigError(path, f"providers.{name}", "table", fields)
            merged = raw.setdefault(name, {})
            for key, value in fields.items():
                if key not in _PROVIDER_FIELDS:
                    raise ConfigError(
                        path,
                        f"providers.{name}.{key}",
                        "one of " + "|".join(_PROVIDER_FIELDS),
                        value,
                    )
                if key in ("timeout",):
                    if isinstance(value, bool) or not isinstance(value, (int, float)):
                        raise ConfigError(
                            path, f"providers.{name}.{key}", "number", value
                        )
                elif key in ("retries", "context_limit"):
                    _expect_int(value, f"providers.{name}.{key}", path)
                else:
                    _expect_str(value, f"providers.{name}.{key}", path)
                merged[key] = value
            sources[f"providers.{name}"] = source
    profiles_out: dict[str, ProviderProfile] = {}
    for name, fields in raw.items():
        profiles_out[name] = ProviderProfile(
            name=name,
            base_url=str(fields.get("base_url", "")),
            model=str(fields.get("model", "")),
            api_key_env=str(fields.get("api_key_env", "")),
            timeout=float(fields.get("timeout", 120.0)),
            retries=int(fields.get("retries", 3)),
            context_limit=fields.get("context_limit"),
        )
    return profiles_out, sources


def load_settings(cwd: Path) -> LoadedSettings:
    """Load effective settings from defaults < global < project (AC-65)."""
    global_path = global_config_path()
    project_dir = cwd / ".hernnessy"
    project_path = project_dir / "config.toml"
    global_data = _read_toml(global_path)
    project_data = _read_toml(project_path)

    settings = Settings()
    sources: dict[str, str] = {}
    _merge_file(settings, global_data, "global", global_path, sources)
    _merge_file(settings, project_data, "project", project_path, sources)
    settings.providers, profile_sources = _merged_profiles(
        global_data, project_data, global_path, project_path
    )
    sources.update(profile_sources)

    def _origin(key: str) -> Path:
        return project_path if sources.get(key) == "project" else global_path

    def _check_range(
        key: str, value: float, minimum: float, *, exclusive: bool
    ) -> None:
        ok = value > minimum if exclusive else value >= minimum
        if not ok:
            expected = (
                f"integer > {minimum:g}" if exclusive else f"integer >= {minimum:g}"
            )
            raise ConfigError(_origin(key), key, expected, value)

    _check_range("max_iterations", settings.max_iterations, 0, exclusive=True)
    _check_range("tool_output_chars", settings.tool_output_chars, 0, exclusive=True)
    _check_range(
        "subagent_concurrency", settings.subagent_concurrency, 1, exclusive=False
    )
    _check_range(
        "subagent_max_iterations", settings.subagent_max_iterations, 1, exclusive=False
    )
    for prof_name, prof in settings.providers.items():
        pkey = f"providers.{prof_name}"
        porigin = _origin(pkey)
        if prof.timeout <= 0:
            raise ConfigError(porigin, f"{pkey}.timeout", "number > 0", prof.timeout)
        if prof.retries < 0:
            raise ConfigError(porigin, f"{pkey}.retries", "integer >= 0", prof.retries)
        if prof.context_limit is not None and prof.context_limit <= 0:
            raise ConfigError(
                porigin,
                f"{pkey}.context_limit",
                "integer > 0",
                prof.context_limit,
            )

    def rules_of(data: dict, path: Path, scope: str) -> list[Rule]:
        perms = data.get("permissions")
        if perms is None:
            return []
        if not isinstance(perms, dict):
            raise ConfigError(path, "permissions", "table", perms)
        return _parse_rules(perms.get("rules"), "config", scope, path)

    loaded = LoadedSettings(
        settings=settings,
        sources=sources,
        global_path=global_path,
        project_path=project_path,
        project_dir=project_dir,
        global_rules=rules_of(global_data, global_path, "global"),
        project_rules=rules_of(project_data, project_path, "project"),
        remembered_rules=load_remembered(project_dir / "permissions.toml"),
        global_raw=global_data,
        project_raw=project_data,
    )
    return loaded


def _toml_scalar(value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return repr(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    raise TypeError(f"unsupported TOML scalar: {type(value).__name__}")


def _emit_table(table: dict, prefix: str, out: list[str]) -> None:
    scalars = {k: v for k, v in table.items() if not isinstance(v, (dict, list))}
    tables = {k: v for k, v in table.items() if isinstance(v, dict)}
    arrays = {k: v for k, v in table.items() if isinstance(v, list)}
    for key, value in scalars.items():
        out.append(f"{key} = {_toml_scalar(value)}")
    for key, value in tables.items():
        header = f"{prefix}.{key}" if prefix else key
        out.append("")
        out.append(f"[{header}]")
        _emit_table(value, header, out)
    for key, value in arrays.items():
        header = f"{prefix}.{key}" if prefix else key
        for item in value:
            out.append("")
            out.append(f"[[{header}]]")
            if isinstance(item, dict):
                _emit_table(item, "", out)


def _emit_toml(data: dict) -> str:
    out: list[str] = []
    _emit_table(data, "", out)
    return "\n".join(out) + "\n"


def fsync_dir(directory: Path) -> None:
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


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        fh.write(text)
        fh.flush()
        os.fsync(fh.fileno())
    tmp.replace(path)
    fsync_dir(path.parent)


def _global_effective(global_raw: dict, global_path: Path) -> Settings:
    settings = Settings()
    _merge_file(settings, global_raw, "global", global_path, {})
    settings.providers, _ = _merged_profiles(global_raw, {}, global_path, global_path)
    return settings


def _profile_dict(p: ProviderProfile) -> dict:
    entry: dict = {
        "base_url": p.base_url,
        "model": p.model,
        "api_key_env": p.api_key_env,
        "timeout": p.timeout,
        "retries": p.retries,
    }
    if p.context_limit is not None:
        entry["context_limit"] = p.context_limit
    return entry


_SCALAR_KEYS = (
    "active_profile",
    "theme",
    "reduce_motion",
    "debug_default",
    "redact_exports",
    "workspace_root",
    "data_dir",
    "max_iterations",
    "tool_output_chars",
    "subagent_concurrency",
    "subagent_max_iterations",
)


def save_project_settings(
    loaded: LoadedSettings,
    settings: Settings,
    *,
    dirty_profiles: set[str],
    deleted_profiles: set[str],
) -> None:
    """Persist settings to the project config (global file untouched).

    Merge-based: starts from the parsed project file so unknown keys and
    untouched sections survive; only values differing from the global
    effective config are written as project overrides, keeping AC-65
    precedence viewable after save. ``permissions.rules`` in the project
    file is preserved verbatim.
    """
    merged: dict = copy.deepcopy(loaded.project_raw)
    global_eff = _global_effective(loaded.global_raw, loaded.global_path)
    for key in _SCALAR_KEYS:
        new_val = getattr(settings, key)
        if new_val != getattr(global_eff, key):
            if new_val is None:
                merged.pop(key, None)
            else:
                merged[key] = new_val
        else:
            merged.pop(key, None)
    providers: dict = dict(merged.get("providers") or {})
    for name in deleted_profiles:
        providers.pop(name, None)
    for name in dirty_profiles:
        profile = settings.providers.get(name)
        if profile is not None:
            providers[name] = _profile_dict(profile)
    if providers:
        merged["providers"] = providers
    else:
        merged.pop("providers", None)
    merged_tools: dict = dict(merged.get("tools") or {})
    tool_names = (
        set(settings.enabled_tools) | set(global_eff.enabled_tools) | set(merged_tools)
    )
    for tool_name in tool_names:
        new_val = settings.enabled_tools.get(tool_name, True)
        if new_val != global_eff.enabled_tools.get(tool_name, True):
            merged_tools[tool_name] = new_val
        else:
            merged_tools.pop(tool_name, None)
    if merged_tools:
        merged["tools"] = merged_tools
    else:
        merged.pop("tools", None)
    _atomic_write(loaded.project_path, _emit_toml(merged))


def load_remembered(path: Path) -> list[Rule]:
    if not path.is_file():
        return []
    data = _read_toml(path)
    return _parse_rules(data.get("rules"), "remembered", "project", path)


def save_remembered(path: Path, rules: list[Rule]) -> None:
    """Persist remembered rules (project scope only — D5/AC-35)."""
    data = {
        "rules": [
            {"action": r.action, "resource": r.resource, "effect": r.effect}
            for r in rules
        ]
    }
    _atomic_write(path, _emit_toml(data))
