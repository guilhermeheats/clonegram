import os
import time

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
