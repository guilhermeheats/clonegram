import stat
import sys
from pathlib import Path

import pytest

from clonegram import cli, install, service


def test_deps_requires_only_tdl_and_python(monkeypatch):
    monkeypatch.setattr(
        install.shutil,
        "which",
        lambda binary: "/bin/" + binary if binary in ("tdl", "python3") else None,
    )
    install._deps()


def test_deps_fail_without_tdl(monkeypatch):
    monkeypatch.setattr(
        install.shutil,
        "which",
        lambda binary: "/bin/" + binary if binary == "python3" else None,
    )
    with pytest.raises(SystemExit):
        install._deps()


def test_write_env_preserves_tuning_keys(tmp_path, monkeypatch):
    env = tmp_path / "env"
    env.write_text("CLONEGRAM_TDL_THREADS=8\n", encoding="utf-8")
    monkeypatch.setenv("CLONEGRAM_ENV_FILE", str(env))
    install._write_env("1", "2", "-1003")
    text = env.read_text(encoding="utf-8")
    assert "CLONEGRAM_TDL_THREADS=8" in text
    assert "CLONEGRAM_SOURCE_ID=1" in text
    assert "CLONEGRAM_CHAT_ID=-1003" in text


def test_unit_text_uses_repo_base_and_tmp_mode(tmp_path, monkeypatch):
    template = tmp_path / "clonegram.service"
    template.write_text(
        "\n".join(
            [
                "[Service]",
                "WorkingDirectory=%h/Projects/clonegram",
                "Environment=CLONEGRAM_DIR=%h/Projects/clonegram",
                "StandardOutput=append:%h/Projects/clonegram/forward-run.log",
                "StandardError=append:%h/Projects/clonegram/forward-run.log",
                "ExecStart=/usr/bin/python3 -u -m clonegram worker",
            ]
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(install, "UNIT_TEMPLATE", str(template))
    monkeypatch.setattr(install, "REPO", "/repo")
    monkeypatch.setattr(install.paths, "BASE", "/data")

    text = install._unit_text("custom.service", "disk")
    assert "WorkingDirectory=/repo" in text
    assert "Environment=CLONEGRAM_DIR=/data" in text
    assert "Environment=CLONEGRAM_TMP_MODE=disk" in text
    assert "StandardOutput=append:/data/forward-run.log" in text
    assert "StandardError=append:/data/forward-run.log" in text
    assert f"{sys.executable} -u -m clonegram worker" in text


def test_set_unit_updates_service_and_cli(monkeypatch):
    monkeypatch.setattr(service, "UNIT", "old.service")
    monkeypatch.setattr(cli, "UNIT", "old.service")
    install._set_unit("custom.service")
    assert service.UNIT == "custom.service"
    assert cli.UNIT == "custom.service"


def test_service_template_has_resource_and_stop_controls():
    text = Path(install.UNIT_TEMPLATE).read_text(encoding="utf-8")
    for line in (
        "CPUWeight=20",
        "IOWeight=10",
        "Nice=10",
        "TimeoutStopSec=120",
        "Restart=on-failure",
    ):
        assert line in text


def test_write_token_is_private(tmp_path):
    path = tmp_path / "bot.token"
    install._write_token(str(path), "secret")
    assert path.read_text(encoding="utf-8") == "secret"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
