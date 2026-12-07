"""Config loading tests: precedence, validation, remembered rules (FR-33/34)."""

from pathlib import Path

import pytest

from hernnessy.config import (
    ConfigError,
    load_remembered,
    load_settings,
    save_project_settings,
    save_remembered,
)
from hernnessy.permissions import Rule


def _setup_xdg(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    xdg = tmp_path / "xdg-config"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(xdg))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg-data"))
    return xdg


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_precedence_project_over_global_over_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    xdg = _setup_xdg(tmp_path, monkeypatch)
    _write(
        xdg / "hernnessy" / "config.toml",
        'theme = "global-theme"\nmax_iterations = 7\n',
    )
    _write(tmp_path / ".hernnessy" / "config.toml", 'theme = "project-theme"\n')
    loaded = load_settings(tmp_path)
    assert loaded.settings.theme == "project-theme"
    assert loaded.settings.max_iterations == 7
    assert loaded.sources["theme"] == "project"
    assert loaded.sources["max_iterations"] == "global"
    assert loaded.sources.get("reduce_motion", "default") == "default"


def test_invalid_type_refuses_to_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setup_xdg(tmp_path, monkeypatch)
    _write(tmp_path / ".hernnessy" / "config.toml", 'max_iterations = "many"\n')
    with pytest.raises(ConfigError) as exc:
        load_settings(tmp_path)
    assert "max_iterations" in str(exc.value)
    assert "expected integer" in str(exc.value)


def test_provider_merge_field_level(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    xdg = _setup_xdg(tmp_path, monkeypatch)
    _write(
        xdg / "hernnessy" / "config.toml",
        '[providers.p]\nbase_url = "http://global/v1"\nmodel = "g-model"\n',
    )
    _write(
        tmp_path / ".hernnessy" / "config.toml", '[providers.p]\nmodel = "p-model"\n'
    )
    loaded = load_settings(tmp_path)
    profile = loaded.settings.providers["p"]
    assert profile.base_url == "http://global/v1"
    assert profile.model == "p-model"


def test_remembered_rules_roundtrip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setup_xdg(tmp_path, monkeypatch)
    path = tmp_path / ".hernnessy" / "permissions.toml"
    rules = [
        Rule("shell", "git *", "allow", source="remembered", scope="project"),
        Rule("write_file", "docs/**", "deny", source="remembered", scope="project"),
    ]
    save_remembered(path, rules)
    assert load_remembered(path) == rules


def test_save_project_settings_roundtrip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setup_xdg(tmp_path, monkeypatch)
    _write(tmp_path / ".hernnessy" / "config.toml", 'theme = "before"\n')
    loaded = load_settings(tmp_path)
    loaded.settings.theme = "after"
    loaded.settings.active_profile = None
    save_project_settings(
        loaded, loaded.settings, dirty_profiles=set(), deleted_profiles=set()
    )
    reloaded = load_settings(tmp_path)
    assert reloaded.settings.theme == "after"
