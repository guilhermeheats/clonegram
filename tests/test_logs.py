import fcntl
import gzip
import os
import sys
import time

import pytest

from clonegram import logs, paths

_REAL_ACTIVE_BLOCK_NAMES = logs._active_block_names


def _write(tmp_path, name, age_days, size=10):
    path = tmp_path / name
    path.write_bytes(b"x" * size)
    mtime = time.time() - age_days * 86400
    os.utime(path, (mtime, mtime))
    return path


def _write_bytes(tmp_path, name, data, age_days):
    path = tmp_path / name
    path.write_bytes(data)
    mtime = time.time() - age_days * 86400
    os.utime(path, (mtime, mtime))
    return path


def _write_gz(tmp_path, name, data, age_days):
    path = tmp_path / name
    with gzip.open(path, "wb") as handle:
        handle.write(data)
    mtime = time.time() - age_days * 86400
    os.utime(path, (mtime, mtime))
    return path


@pytest.fixture(autouse=True)
def _isolate_active_blocks(monkeypatch):
    monkeypatch.setattr(logs, "_active_block_names", lambda: set())


def test_active_block_names_parses_tdl_cmdline(monkeypatch):
    monkeypatch.setattr(logs, "_active_block_names", _REAL_ACTIVE_BLOCK_NAMES)
    monkeypatch.setattr(logs.service, "pid", lambda: 123)
    monkeypatch.setattr(logs.service, "worker_tdl_pids", lambda pid=None: [456])
    monkeypatch.setattr(
        logs.service,
        "_cmdline",
        lambda pid: [
            "tdl",
            "forward",
            "--from",
            "/data/parts2/7/003.json",
            "--to",
            "dest",
        ],
    )
    assert logs._active_block_names() == {"7-3.log"}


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


def test_parse_size_accepts_bytes_and_binary_suffixes():
    assert logs.parse_size("0") == 0
    assert logs.parse_size("1024") == 1024
    assert logs.parse_size("512MiB") == 512 << 20
    assert logs.parse_size("2GiB") == 2 << 30
    assert logs.parse_size("4KB") == 4096
    assert logs.parse_size(123) == 123
    for invalid in ("", "-1", "abc", "10XB", None, True):
        with pytest.raises(ValueError):
            logs.parse_size(invalid)


def test_prune_compresses_old_logs_preserving_content_mode_and_mtime(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(paths, "LOG_DIR", str(tmp_path))
    monkeypatch.setattr(logs, "_active_block_names", lambda: set())
    data = b"line1\nline2\n\x1b[31mERROR\x1b[0m\n"
    old = _write_bytes(tmp_path, "old.log", data, 2)
    os.chmod(old, 0o640)
    old_mtime = old.stat().st_mtime
    new = _write_bytes(tmp_path, "new.log", b"live\n", 0)
    assert (
        logs.prune(
            days=3,
            compress_after_days=1,
            max_bytes=0,
            assume_yes=True,
        )
        == 0
    )
    assert not old.exists()
    assert new.exists()
    gz = tmp_path / "old.log.gz"
    assert gzip.open(gz, "rb").read() == data
    assert gz.stat().st_mode & 0o777 == 0o640
    assert int(gz.stat().st_mtime) == int(old_mtime)
    assert not list(tmp_path.glob("*.tmp"))


def test_prune_removes_old_gz_and_plain_logs_by_days(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "LOG_DIR", str(tmp_path))
    monkeypatch.setattr(logs, "_active_block_names", lambda: set())
    old_gz = _write_gz(tmp_path, "old.log.gz", b"old\n", 10)
    old_log = _write(tmp_path, "older.log", 10)
    new = _write(tmp_path, "latest.log", 0)
    assert logs.prune(days=3, max_bytes=0, assume_yes=True) == 0
    assert not old_gz.exists()
    assert not old_log.exists()
    assert new.exists()


def test_prune_dry_run_lists_compression_and_removal_without_changes(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.setattr(paths, "LOG_DIR", str(tmp_path))
    monkeypatch.setattr(logs, "_active_block_names", lambda: set())
    compress = _write(tmp_path, "compress.log", 2)
    remove = _write(tmp_path, "remove.log", 10)
    new = _write(tmp_path, "new.log", 0)
    before = {
        p.name: (p.stat().st_ino, p.stat().st_mtime_ns, p.read_bytes())
        for p in (compress, remove, new)
    }
    assert (
        logs.prune(
            days=3,
            compress_after_days=1,
            max_bytes=0,
            dry_run=True,
        )
        == 0
    )
    out = capsys.readouterr().out
    assert "would compress:" in out
    assert "would remove:" in out
    assert "compress.log" in out and "remove.log" in out
    for p in (compress, remove, new):
        assert p.exists()
        assert (p.stat().st_ino, p.stat().st_mtime_ns, p.read_bytes()) == before[p.name]
    assert not (tmp_path / "compress.log.gz").exists()
    assert not (tmp_path.parent / "forward-logs.lock").exists()


def test_prune_max_bytes_compresses_then_removes_oldest(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "LOG_DIR", str(tmp_path))
    monkeypatch.setattr(logs, "_active_block_names", lambda: set())
    # Incompressible payloads make the compressed quota exceed the limit.
    old = _write_bytes(tmp_path, "a.log", os.urandom(1500), 2)
    middle = _write_bytes(tmp_path, "b.log", os.urandom(1500), 1.2)
    new = _write_bytes(tmp_path, "latest.log", b"live\n", 0)
    limit = 1800
    assert (
        logs.prune(
            days=10,
            compress_after_days=1,
            max_bytes=limit,
            assume_yes=True,
        )
        == 0
    )
    assert not old.exists()
    assert not (tmp_path / "a.log.gz").exists()
    assert not middle.exists()
    assert (tmp_path / "b.log.gz").exists()
    assert new.exists()
    total = sum(p.stat().st_size for p in tmp_path.iterdir() if p.is_file())
    assert total <= limit


def test_prune_protects_active_block_and_latest_log(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "LOG_DIR", str(tmp_path))
    active = _write_bytes(tmp_path, "1-2.log", b"x" * 500, 30)
    monkeypatch.setattr(logs, "_active_block_names", lambda: {"1-2.log"})
    other = _write_bytes(tmp_path, "1-3.log", b"y" * 500, 30)
    latest = _write_bytes(tmp_path, "latest.log", b"z", 0)
    assert (
        logs.prune(
            days=3,
            compress_after_days=1,
            max_bytes=1,
            assume_yes=True,
        )
        == 0
    )
    assert active.exists()
    assert latest.exists()
    assert not other.exists()
    assert not (tmp_path / "1-3.log.gz").exists()


def test_prune_env_options_precedence_and_invalid_env_warns(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.setattr(paths, "LOG_DIR", str(tmp_path))
    monkeypatch.setattr(logs, "_active_block_names", lambda: set())
    old = _write_bytes(tmp_path, "old.log", b"x" * 2000, 2)
    new = _write_bytes(tmp_path, "new.log", b"y", 0)
    monkeypatch.setenv("CLONEGRAM_LOGS_COMPRESS_AFTER_DAYS", "bogus")
    monkeypatch.setenv("CLONEGRAM_LOGS_MAX_BYTES", "1MiB")
    assert logs.prune(days=3, max_bytes=0, dry_run=True) == 0
    err = capsys.readouterr().err
    assert "warning:" in err and "CLONEGRAM_LOGS_COMPRESS_AFTER_DAYS" in err
    assert old.exists() and new.exists()
    # Explicit CLI value overrides the environment and disables compression.
    assert (
        logs.prune(
            days=3,
            compress_after_days=99,
            max_bytes=0,
            assume_yes=True,
        )
        == 0
    )
    assert old.exists() and new.exists()


def test_prune_invalid_options_and_install_flags(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(paths, "LOG_DIR", str(tmp_path))
    assert logs.prune(days=3, compress_after_days=0) == 2
    assert "--compress-after-days" in capsys.readouterr().err
    assert logs.prune(days=3, max_bytes="bad") == 2
    assert "--max-bytes" in capsys.readouterr().err


def test_prune_ignores_symlinks_and_directories(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "LOG_DIR", str(tmp_path))
    monkeypatch.setattr(logs, "_active_block_names", lambda: set())
    outside = tmp_path.parent / "outside-target.log"
    outside.write_bytes(b"secret")
    old_mtime = time.time() - 10 * 86400
    os.utime(outside, (old_mtime, old_mtime))
    link = tmp_path / "evil.log"
    os.symlink(outside, link)
    (tmp_path / "dir.log").mkdir()
    new = _write(tmp_path, "latest.log", 0)
    assert logs.prune(days=3, max_bytes=0, assume_yes=True) == 0
    assert outside.exists() and outside.read_bytes() == b"secret"
    assert link.is_symlink()
    assert new.exists()


def test_prune_gz_collision_keeps_newer_and_replaces_older(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "LOG_DIR", str(tmp_path))
    monkeypatch.setattr(logs, "_active_block_names", lambda: set())
    # Latest log protects only the current log, not these older candidates.
    _write_bytes(tmp_path, "latest.log", b"live\n", 0)
    # Existing gz is newer than the plain log: keep both, do not overwrite gz.
    source = _write_bytes(tmp_path, "keep.log", b"new content\n", 2)
    gz_new = _write_gz(tmp_path, "keep.log.gz", b"existing gz\n", 0)
    # Existing gz is older than the plain log: replace it atomically.
    source2 = _write_bytes(tmp_path, "replace.log", b"replacement\n", 4)
    gz_old = _write_gz(tmp_path, "replace.log.gz", b"stale gz\n", 5)
    assert (
        logs.prune(
            days=10,
            compress_after_days=1,
            max_bytes=0,
            assume_yes=True,
        )
        == 0
    )
    assert source.exists()
    assert gzip.open(gz_new, "rb").read() == b"existing gz\n"
    assert gz_old.exists()
    assert not source2.exists()
    assert gzip.open(gz_old, "rb").read() == b"replacement\n"


def test_prune_replaces_old_gz_scheduled_for_removal_without_conflict(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.setattr(paths, "LOG_DIR", str(tmp_path))
    monkeypatch.setattr(logs, "_active_block_names", lambda: set())
    old_gz = _write_gz(tmp_path, "old.log.gz", b"stale\n", 10)
    source = _write_bytes(tmp_path, "old.log", b"fresh content\n", 2)
    latest = _write_bytes(tmp_path, "latest.log", b"live\n", 0)
    assert (
        logs.prune(
            days=3,
            compress_after_days=1,
            max_bytes=0,
            assume_yes=True,
        )
        == 0
    )
    err = capsys.readouterr().err
    assert "error:" not in err
    assert not source.exists()
    assert old_gz.exists()
    assert gzip.open(old_gz, "rb").read() == b"fresh content\n"
    assert latest.exists()


def test_prune_replacing_existing_gz_does_not_double_count_quota(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "LOG_DIR", str(tmp_path))
    monkeypatch.setattr(logs, "_active_block_names", lambda: set())
    old_gz = _write_gz(tmp_path, "x.log.gz", os.urandom(1000), 5)
    source = _write_bytes(tmp_path, "x.log", b"replacement\n" * 100, 4)
    latest = _write_bytes(tmp_path, "latest.log", b"live\n", 0)
    assert (
        logs.prune(
            days=10,
            compress_after_days=1,
            max_bytes=500,
            assume_yes=True,
        )
        == 0
    )
    assert not source.exists()
    assert old_gz.exists()
    assert gzip.open(old_gz, "rb").read() == b"replacement\n" * 100
    assert old_gz.stat().st_size <= 500
    assert latest.exists()


def test_prune_compression_failure_keeps_original_and_returns_one(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.setattr(paths, "LOG_DIR", str(tmp_path))
    monkeypatch.setattr(logs, "_active_block_names", lambda: set())
    old = _write_bytes(tmp_path, "old.log", b"content\n", 2)
    new = _write_bytes(tmp_path, "new.log", b"live\n", 0)

    def fail(_entry):
        raise OSError("disk full")

    monkeypatch.setattr(logs, "_compress_entry", fail)
    assert (
        logs.prune(
            days=3,
            compress_after_days=1,
            max_bytes=0,
            assume_yes=True,
        )
        == 1
    )
    assert old.exists() and old.read_bytes() == b"content\n"
    assert new.exists()
    assert not (tmp_path / "old.log.gz").exists()
    assert "error:" in capsys.readouterr().err


def test_prune_cleans_stale_compression_temps_only(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "LOG_DIR", str(tmp_path))
    monkeypatch.setattr(logs, "_active_block_names", lambda: set())
    latest = _write_bytes(tmp_path, "latest.log", b"live\n", 0)
    stale = tmp_path / ".old.log.gz.dead.tmp"
    stale.write_bytes(b"old temp")
    stale_mtime = time.time() - 5 * 3600
    os.utime(stale, (stale_mtime, stale_mtime))
    fresh = tmp_path / ".new.log.gz.live.tmp"
    fresh.write_bytes(b"new temp")
    assert logs.prune(days=3, max_bytes=0, dry_run=False, assume_yes=True) == 0
    assert not stale.exists()
    assert fresh.exists()
    assert latest.exists()


def test_prune_grace_protects_recent_non_latest_active_fallback(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "LOG_DIR", str(tmp_path))
    monkeypatch.setattr(logs, "_active_block_names", lambda: set())
    active_recent = _write_bytes(tmp_path, "active.log", b"x" * 500, 20 / (24 * 60))
    newer = _write_bytes(tmp_path, "newer.log", b"y" * 500, 0)
    assert (
        logs.prune(
            days=3,
            compress_after_days=1,
            max_bytes=1,
            assume_yes=True,
        )
        == 0
    )
    assert active_recent.exists()
    assert newer.exists()
    assert not (tmp_path / "active.log.gz").exists()


def test_compress_entry_rejects_symlink_swap(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "LOG_DIR", str(tmp_path))
    monkeypatch.setattr(logs, "_active_block_names", lambda: set())
    source = _write_bytes(tmp_path, "swap.log", b"content\n", 2)
    entry = logs._log_entries()[0]
    outside = tmp_path.parent / "outside-swap.log"
    outside.write_bytes(b"external\n")
    source.unlink()
    os.symlink(outside, source)
    with pytest.raises(OSError):
        logs._compress_entry(entry)
    assert outside.read_bytes() == b"external\n"
    assert not (tmp_path / "swap.log.gz").exists()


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
