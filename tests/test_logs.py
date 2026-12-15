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
