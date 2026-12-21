import os
import subprocess
import time

from clonegram.telegram import tdl


def _timeout(*args, **kwargs):
    raise subprocess.TimeoutExpired(cmd=args[0] if args else "tdl", timeout=1)


def test_export_topic_timeout(monkeypatch):
    monkeypatch.setattr(tdl.subprocess, "run", _timeout)
    result = tdl.export_topic(1, 2, "/tmp/out", timeout=1)
    assert result.returncode == 124


def test_download_timeout(monkeypatch):
    monkeypatch.setattr(tdl.subprocess, "run", _timeout)
    result = tdl.download("https://example.invalid", "/tmp/out", timeout=1)
    assert result.returncode == 124


def test_chat_ls_timeout(monkeypatch, tmp_path):
    monkeypatch.setattr(tdl.subprocess, "run", _timeout)
    result = tdl.chat_ls(str(tmp_path / "chats.json"), timeout=1)
    assert result.returncode == 124


def _capture(monkeypatch):
    seen = {}

    def fake_run(cmd, **kwargs):
        seen["cmd"] = cmd
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(tdl.subprocess, "run", fake_run)
    return seen


def test_forward_default_options(monkeypatch, tmp_path):
    seen = _capture(monkeypatch)
    rc, timed_out = tdl.forward(
        "part.json", "999", 7, {}, 10, str(tmp_path / "log"), dry_run=True
    )
    assert (rc, timed_out) == (0, False)
    cmd = seen["cmd"]
    assert cmd[cmd.index("--threads") + 1] == "16"
    assert cmd[cmd.index("--pool") + 1] == "16"
    assert cmd[cmd.index("--limit") + 1] == "2"
    assert cmd[cmd.index("--delay") + 1] == "200ms"
    assert cmd[-1] == "--dry-run"


def test_forward_custom_options(monkeypatch, tmp_path):
    seen = _capture(monkeypatch)
    options = {"threads": 4, "pool": 8, "delay": "1s", "limit": 3}
    tdl.forward(
        "part.json",
        "999",
        7,
        {},
        10,
        str(tmp_path / "log"),
        dry_run=True,
        options=options,
    )
    cmd = seen["cmd"]
    assert cmd[cmd.index("--threads") + 1] == "4"
    assert cmd[cmd.index("--pool") + 1] == "8"
    assert cmd[cmd.index("--limit") + 1] == "3"
    assert cmd[cmd.index("--delay") + 1] == "1s"


def test_auth_error_line():
    assert "not authorized" in tdl.auth_error_line(
        "Error: not authorized. please login first"
    )
    assert tdl.auth_error_line("AUTH_KEY_UNREGISTERED") == "AUTH_KEY_UNREGISTERED"
    assert tdl.auth_error_line("erro qualquer") == ""
    assert tdl.auth_error_line("") == ""


def test_forward_cancels_active_process_group(tmp_path, monkeypatch):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake_tdl = bin_dir / "tdl"
    fake_tdl.write_text("#!/bin/sh\nexec sleep 30\n", encoding="utf-8")
    fake_tdl.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ.get('PATH', '')}")
    started = time.monotonic()
    rc, timed_out = tdl.forward(
        "part.json",
        "999",
        7,
        os.environ.copy(),
        30,
        str(tmp_path / "log"),
        cancel=lambda: time.monotonic() - started >= 0.2,
        cancel_grace=0.5,
    )
    assert timed_out is False
    assert rc != 0
    assert time.monotonic() - started < 5
