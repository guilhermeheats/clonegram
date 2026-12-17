import os
import sys
import time

import pytest

from clonegram import logs, paths


def _write(tmp_path, name, age_days, size=10):
    path = tmp_path / name
    path.write_bytes(b"x" * size)
    mtime = time.time() - age_days * 86400
    os.utime(path, (mtime, mtime))
    return path


def test_prune_dry_run_does_not_remove(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(paths, "LOG_DIR", str(tmp_path))
    old = _write(tmp_path, "old.log", 10)
    new = _write(tmp_path, "new.log", 0)
    assert logs.prune(days=3, dry_run=True) == 0
    assert old.exists() and new.exists()
    assert "old.log" in capsys.readouterr().out


def test_prune_removes_only_old_logs(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "LOG_DIR", str(tmp_path))
    old = _write(tmp_path, "old.log", 10)
    new = _write(tmp_path, "new.log", 0)
    keep = _write(tmp_path, "keep.txt", 20)
    assert logs.prune(days=3, assume_yes=True) == 0
    assert not old.exists()
    assert new.exists() and keep.exists()


def test_prune_keeps_latest_log(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "LOG_DIR", str(tmp_path))
    older = _write(tmp_path, "older.log", 20)
    latest = _write(tmp_path, "latest.log", 10)
    assert logs.prune(days=3, assume_yes=True) == 0
    assert not older.exists()
    assert latest.exists()


def test_prune_decline(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "LOG_DIR", str(tmp_path))
    old = _write(tmp_path, "old.log", 10)
    new = _write(tmp_path, "new.log", 0)
    monkeypatch.setattr("builtins.input", lambda _prompt: "n")
    assert logs.prune(days=3) == 0
    assert old.exists() and new.exists()


def test_prune_invalid_days(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(paths, "LOG_DIR", str(tmp_path))
    assert logs.prune(days=0) == 2
    assert "--days" in capsys.readouterr().err


def test_prune_missing_dir(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(paths, "LOG_DIR", str(tmp_path / "missing"))
    assert logs.prune() == 0
    assert "nada a remover" in capsys.readouterr().out


def test_install_uninstall_timer(tmp_path, monkeypatch, capsys):
    calls = []
    monkeypatch.setattr(logs, "UNIT_DIR", str(tmp_path))
    monkeypatch.setattr(
        logs, "_systemctl", lambda *args, timeout=30: calls.append(args) or (True, "")
    )
    assert logs.install_timer(days=7) == 0
    service = (tmp_path / "clonegram-prune.service").read_text(encoding="utf-8")
    timer = (tmp_path / "clonegram-prune.timer").read_text(encoding="utf-8")
    assert "prune-logs --days 7 -y" in service
    assert "OnCalendar=" in timer
    assert "Persistent=true" in timer
    assert ("daemon-reload",) in calls
    assert ("enable", "--now", "clonegram-prune.timer") in calls
    assert "timer de prune instalado" in capsys.readouterr().out
    assert logs.uninstall_timer() == 0
    assert not (tmp_path / "clonegram-prune.service").exists()
    assert not (tmp_path / "clonegram-prune.timer").exists()
    assert ("disable", "--now", "clonegram-prune.timer") in calls


def test_install_timer_invalid_days_and_error(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(logs, "UNIT_DIR", str(tmp_path))
    assert logs.install_timer(days=0) == 2
    assert "--days" in capsys.readouterr().err
    blocker = tmp_path / "blocker"
    blocker.write_text("x", encoding="utf-8")
    monkeypatch.setattr(logs, "UNIT_DIR", str(blocker))
    assert logs.install_timer() == 1
    assert "erro:" in capsys.readouterr().err


def test_unit_text_separates_repo_and_base(tmp_path, monkeypatch):
    monkeypatch.setattr(logs, "REPO", "/tmp/code")
    monkeypatch.setattr(logs.paths, "BASE", "/tmp/data")
    text = logs._unit_text(logs.SERVICE_TEMPLATE, days=5)
    assert "WorkingDirectory=/tmp/code" in text
    assert "Environment=CLONEGRAM_DIR=/tmp/data" in text
    assert f"ExecStart={sys.executable} -m clonegram prune-logs --days 5 -y" in text
    assert "{{DAYS}}" not in text


def test_unit_text_requires_placeholder(tmp_path):
    template = tmp_path / "bad.service"
    template.write_text(
        "WorkingDirectory=%h/Projects/clonegram\n"
        "Environment=CLONEGRAM_DIR=%h/Projects/clonegram\n"
        "ExecStart=/usr/bin/python3 -m clonegram prune-logs --days 3 -y\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError):
        logs._unit_text(str(template))


def test_install_timer_systemctl_errors(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(logs, "UNIT_DIR", str(tmp_path))
    monkeypatch.setattr(logs, "_systemctl", lambda *args, timeout=30: (False, "boom"))
    assert logs.install_timer() == 1
    assert "erro:" in capsys.readouterr().err


def test_uninstall_timer_errors(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(logs, "UNIT_DIR", str(tmp_path))
    for name in ("clonegram-prune.service", "clonegram-prune.timer"):
        (tmp_path / name).write_text("x", encoding="utf-8")
    monkeypatch.setattr(logs, "_systemctl", lambda *args, timeout=30: (False, "boom"))
    assert logs.uninstall_timer() == 1
    err = capsys.readouterr().err
    assert "disable timer" in err
    assert "daemon-reload" in err


def test_install_timer_enable_error(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(logs, "UNIT_DIR", str(tmp_path))
    responses = iter([(True, ""), (False, "boom")])
    monkeypatch.setattr(logs, "_systemctl", lambda *args, timeout=30: next(responses))
    assert logs.install_timer() == 1
    assert "enable timer" in capsys.readouterr().err


def test_uninstall_timer_missing_unit_is_idempotent(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(logs, "UNIT_DIR", str(tmp_path))
    monkeypatch.setattr(
        logs, "_systemctl", lambda *args, timeout=30: (False, "does not exist")
    )
    assert logs.uninstall_timer() == 0
    assert "já ausente" in capsys.readouterr().out


def test_uninstall_timer_ignores_missing_loaded_unit(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(logs, "UNIT_DIR", str(tmp_path))
    for name in ("clonegram-prune.service", "clonegram-prune.timer"):
        (tmp_path / name).write_text("x", encoding="utf-8")
    responses = iter(
        [(False, "Unit file clonegram-prune.timer does not exist."), (True, "")]
    )
    monkeypatch.setattr(logs, "_systemctl", lambda *args, timeout=30: next(responses))
    assert logs.uninstall_timer() == 0
    assert "removido" in capsys.readouterr().out


def test_uninstall_timer_remove_error(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(logs, "UNIT_DIR", str(tmp_path))
    for name in ("clonegram-prune.service", "clonegram-prune.timer"):
        (tmp_path / name).write_text("x", encoding="utf-8")
    monkeypatch.setattr(logs, "_systemctl", lambda *args, timeout=30: (True, ""))

    def deny(_path):
        raise PermissionError("denied")

    monkeypatch.setattr(logs.os, "remove", deny)
    assert logs.uninstall_timer() == 1
    assert "remover" in capsys.readouterr().err
