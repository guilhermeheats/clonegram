import sys

import pytest

from tgclone import cli, install, service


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
    env.write_text("TGCLONE_TDL_THREADS=8\n", encoding="utf-8")
    monkeypatch.setenv("TGCLONE_ENV_FILE", str(env))
    install._write_env("1", "2", "-1003")
    text = env.read_text(encoding="utf-8")
    assert "TGCLONE_TDL_THREADS=8" in text
    assert "TGCLONE_SOURCE_ID=1" in text
    assert "TGCLONE_CHAT_ID=-1003" in text


def test_unit_text_uses_repo_base_and_tmp_mode(tmp_path, monkeypatch):
    template = tmp_path / "tgclone.service"
    template.write_text(
        "\n".join(
            [
                "[Service]",
                "WorkingDirectory=%h/Projects/tg-clone",
                "Environment=TGCLONE_DIR=%h/Projects/tg-clone",
                "StandardOutput=append:%h/Projects/tg-clone/forward-run.log",
                "StandardError=append:%h/Projects/tg-clone/forward-run.log",
                "ExecStart=/usr/bin/python3 -u -m tgclone worker",
            ]
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(install, "UNIT_TEMPLATE", str(template))
    monkeypatch.setattr(install, "REPO", "/repo")
    monkeypatch.setattr(install.paths, "BASE", "/data")

    text = install._unit_text("custom.service", "disk")
    assert "WorkingDirectory=/repo" in text
    assert "Environment=TGCLONE_DIR=/data" in text
    assert "Environment=TGCLONE_TMP_MODE=disk" in text
    assert "StandardOutput=append:/data/forward-run.log" in text
    assert "StandardError=append:/data/forward-run.log" in text
    assert f"{sys.executable} -u -m tgclone worker" in text


def test_set_unit_updates_service_and_cli(monkeypatch):
    monkeypatch.setattr(service, "UNIT", "old.service")
    monkeypatch.setattr(cli, "UNIT", "old.service")
    install._set_unit("custom.service")
    assert service.UNIT == "custom.service"
    assert cli.UNIT == "custom.service"
