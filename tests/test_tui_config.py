import json

import pytest

from clonegram import tui_config


def test_default(tmp_path, monkeypatch):
    monkeypatch.delenv("CLONEGRAM_TUI_DENSITY", raising=False)
    assert tui_config.load_density(str(tmp_path / "none.json")) == "full"


def test_env_override(tmp_path, monkeypatch):
    monkeypatch.setenv("CLONEGRAM_TUI_DENSITY", "essential")
    assert tui_config.load_density(str(tmp_path / "none.json")) == "essential"


def test_file_value(tmp_path, monkeypatch):
    monkeypatch.delenv("CLONEGRAM_TUI_DENSITY", raising=False)
    path = tmp_path / "tui.json"
    path.write_text(json.dumps({"density": "essential"}), encoding="utf-8")
    assert tui_config.load_density(str(path)) == "essential"


def test_invalid_file_falls_back(tmp_path, monkeypatch):
    monkeypatch.delenv("CLONEGRAM_TUI_DENSITY", raising=False)
    path = tmp_path / "tui.json"
    path.write_text("{invalido", encoding="utf-8")
    assert tui_config.load_density(str(path)) == "full"
    path.write_text(json.dumps({"density": "x"}), encoding="utf-8")
    assert tui_config.load_density(str(path)) == "full"


def test_save_and_toggle(tmp_path, monkeypatch):
    monkeypatch.delenv("CLONEGRAM_TUI_DENSITY", raising=False)
    monkeypatch.delenv("CLONEGRAM_TUI_THEME", raising=False)
    path = tmp_path / "tui.json"
    assert tui_config.save_density("essential", str(path)) == "essential"
    assert tui_config.load_density(str(path)) == "essential"
    assert json.loads(path.read_text(encoding="utf-8")) == {
        "density": "essential",
        "theme": "dark",
    }
    assert tui_config.toggle_density("full") == "essential"
    assert tui_config.toggle_density("essential") == "full"


def test_theme_default_env_and_file(tmp_path, monkeypatch):
    monkeypatch.delenv("CLONEGRAM_TUI_THEME", raising=False)
    path = tmp_path / "tui.json"
    assert tui_config.load_theme(str(path)) == "dark"
    monkeypatch.setenv("CLONEGRAM_TUI_THEME", "light")
    assert tui_config.load_theme(str(path)) == "light"
    monkeypatch.delenv("CLONEGRAM_TUI_THEME", raising=False)
    path.write_text(json.dumps({"theme": "mono"}), encoding="utf-8")
    assert tui_config.load_theme(str(path)) == "mono"
    path.write_text(json.dumps({"theme": "x"}), encoding="utf-8")
    assert tui_config.load_theme(str(path)) == "dark"


def test_save_theme_preserves_density(tmp_path, monkeypatch):
    monkeypatch.delenv("CLONEGRAM_TUI_DENSITY", raising=False)
    monkeypatch.delenv("CLONEGRAM_TUI_THEME", raising=False)
    path = tmp_path / "tui.json"
    tui_config.save_density("essential", str(path))
    assert tui_config.save_theme("light", str(path)) == "light"
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data == {"density": "essential", "theme": "light"}


def test_save_density_preserves_theme(tmp_path, monkeypatch):
    monkeypatch.delenv("CLONEGRAM_TUI_DENSITY", raising=False)
    monkeypatch.delenv("CLONEGRAM_TUI_THEME", raising=False)
    path = tmp_path / "tui.json"
    tui_config.save_theme("mono", str(path))
    assert tui_config.save_density("full", str(path)) == "full"
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data == {"density": "full", "theme": "mono"}


def test_toggle_theme_cycle():
    assert tui_config.toggle_theme("dark") == "light"
    assert tui_config.toggle_theme("light") == "mono"
    assert tui_config.toggle_theme("mono") == "dark"
    assert tui_config.toggle_theme("invalid") == "dark"


@pytest.mark.parametrize("value", ["full", "essential", "invalid"])
def test_save_validates(value, tmp_path):
    path = tmp_path / "tui.json"
    saved = tui_config.save_density(value, str(path))
    assert saved in tui_config.VALID
