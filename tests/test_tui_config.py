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
    path = tmp_path / "tui.json"
    assert tui_config.save_density("essential", str(path)) == "essential"
    assert tui_config.load_density(str(path)) == "essential"
    assert json.loads(path.read_text(encoding="utf-8")) == {"density": "essential"}
    assert tui_config.toggle_density("full") == "essential"
    assert tui_config.toggle_density("essential") == "full"


@pytest.mark.parametrize("value", ["full", "essential", "invalid"])
def test_save_validates(value, tmp_path):
    path = tmp_path / "tui.json"
    saved = tui_config.save_density(value, str(path))
    assert saved in tui_config.VALID
