import fcntl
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


def test_prune_decline(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(paths, "LOG_DIR", str(tmp_path))
    old = _write(tmp_path, "old.log", 10)
    new = _write(tmp_path, "new.log", 0)
    monkeypatch.setattr("builtins.input", lambda _prompt: "n")
    assert logs.prune(days=3) == 0
    assert old.exists() and new.exists()
    assert "canceled" in capsys.readouterr().out


@pytest.mark.parametrize("answer", ("y", "yes", "Y", "YES"))
def test_prune_confirm_accepts_yes(tmp_path, monkeypatch, capsys, answer):
    monkeypatch.setattr(paths, "LOG_DIR", str(tmp_path))
    old = _write(tmp_path, "old.log", 10)
    new = _write(tmp_path, "new.log", 0)
    monkeypatch.setattr("builtins.input", lambda _prompt: answer)
    assert logs.prune(days=3) == 0
    assert not old.exists()
    assert new.exists()
    out = capsys.readouterr().out
    assert "removed=1 freed=" in out


@pytest.mark.parametrize("answer", ("n", "no", "N", "NO", "s", "sim", "não", "nao"))
def test_prune_confirm_rejects_no_and_legacy(tmp_path, monkeypatch, capsys, answer):
    monkeypatch.setattr(paths, "LOG_DIR", str(tmp_path))
    old = _write(tmp_path, "old.log", 10)
    new = _write(tmp_path, "new.log", 0)
    monkeypatch.setattr("builtins.input", lambda _prompt: answer)
    assert logs.prune(days=3) == 0
    assert old.exists() and new.exists()
    assert "canceled" in capsys.readouterr().out


def test_prune_invalid_days(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(paths, "LOG_DIR", str(tmp_path))
    assert logs.prune(days=0) == 2
    assert "--days" in capsys.readouterr().err


def test_prune_missing_dir(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(paths, "LOG_DIR", str(tmp_path / "missing"))
    assert logs.prune() == 0
    assert "nothing to remove" in capsys.readouterr().out


def test_prune_lock_conflict(tmp_path, monkeypatch, capsys):
    log_dir = tmp_path / "forward-logs"
    log_dir.mkdir()
    monkeypatch.setattr(paths, "LOG_DIR", str(log_dir))
    old = _write(log_dir, "old.log", 10)
    new = _write(log_dir, "new.log", 0)
    lock_path = tmp_path / "forward-logs.lock"
    with open(lock_path, "w", encoding="utf-8") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert logs.prune(days=3, assume_yes=True) == 1
    assert old.exists()
    assert "another prune-logs is running" in capsys.readouterr().err
    assert logs.prune(days=3, assume_yes=True) == 0
    assert not old.exists()
    assert new.exists()


def test_rotate_run_log_below_threshold(tmp_path):
    path = tmp_path / "forward-run.log"
    path.write_text("small", encoding="utf-8")
    assert logs.rotate_run_log(str(path), max_bytes=1024, keep=3) is False
    assert path.read_text(encoding="utf-8") == "small"
    assert not (tmp_path / "forward-run.log.1").exists()


def test_rotate_run_log_copies_truncates_and_keeps(tmp_path):
    path = tmp_path / "forward-run.log"
    path.write_bytes(b"a" * 100)
    os.chmod(path, 0o640)
    assert logs.rotate_run_log(str(path), max_bytes=10, keep=3) is True
    assert path.read_bytes() == b""
    backup = tmp_path / "forward-run.log.1"
    assert backup.read_bytes() == b"a" * 100
    assert oct(backup.stat().st_mode & 0o777) == "0o640"

    for content in (b"b", b"c", b"d"):
        path.write_bytes(content * 100)
        assert logs.rotate_run_log(str(path), max_bytes=10, keep=3) is True
    assert (tmp_path / "forward-run.log.1").read_bytes() == b"d" * 100
    assert (tmp_path / "forward-run.log.2").read_bytes() == b"c" * 100
    assert (tmp_path / "forward-run.log.3").read_bytes() == b"b" * 100
    assert not (tmp_path / "forward-run.log.4").exists()
    assert not (tmp_path / "forward-run.log.1.tmp").exists()


def test_rotate_run_log_missing_and_invalid_options(tmp_path):
    assert logs.rotate_run_log(str(tmp_path / "missing")) is False
    path = tmp_path / "forward-run.log"
    path.write_bytes(b"x" * 100)
    assert logs.rotate_run_log(str(path), max_bytes=0) is False
    assert logs.rotate_run_log(str(path), max_bytes=10, keep=0) is False


def test_rotate_run_log_preserves_backups_on_copy_failure(tmp_path, monkeypatch):
    path = tmp_path / "forward-run.log"
    path.write_bytes(b"current" * 10)
    for index, content in enumerate((b"one", b"two", b"three"), start=1):
        (tmp_path / f"forward-run.log.{index}").write_bytes(content)

    def fail(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(logs.shutil, "copyfileobj", fail)
    assert logs.rotate_run_log(str(path), max_bytes=10, keep=3) is False
    assert path.read_bytes() == b"current" * 10
    assert (tmp_path / "forward-run.log.1").read_bytes() == b"one"
    assert (tmp_path / "forward-run.log.2").read_bytes() == b"two"
    assert (tmp_path / "forward-run.log.3").read_bytes() == b"three"
    assert not (tmp_path / "forward-run.log.1.tmp").exists()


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
    assert "prune timer installed" in capsys.readouterr().out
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
    assert "error:" in capsys.readouterr().err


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
    assert "error:" in capsys.readouterr().err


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
    assert "already absent" in capsys.readouterr().out


def test_uninstall_timer_ignores_missing_loaded_unit(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(logs, "UNIT_DIR", str(tmp_path))
    for name in ("clonegram-prune.service", "clonegram-prune.timer"):
        (tmp_path / name).write_text("x", encoding="utf-8")
    responses = iter(
        [(False, "Unit file clonegram-prune.timer does not exist."), (True, "")]
    )
    monkeypatch.setattr(logs, "_systemctl", lambda *args, timeout=30: next(responses))
    assert logs.uninstall_timer() == 0
    assert "prune timer removed" in capsys.readouterr().out


def test_uninstall_timer_remove_error(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(logs, "UNIT_DIR", str(tmp_path))
    for name in ("clonegram-prune.service", "clonegram-prune.timer"):
        (tmp_path / name).write_text("x", encoding="utf-8")
    monkeypatch.setattr(logs, "_systemctl", lambda *args, timeout=30: (True, ""))

    def deny(_path):
        raise PermissionError("denied")

    monkeypatch.setattr(logs.os, "remove", deny)
    assert logs.uninstall_timer() == 1
    assert "error: remove" in capsys.readouterr().err
