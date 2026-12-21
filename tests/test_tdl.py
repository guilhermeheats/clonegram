import os
import signal
import subprocess
import time

from clonegram.telegram import tdl


def _timeout(*args, **kwargs):
    raise subprocess.TimeoutExpired(cmd=args[0] if args else "tdl", timeout=1)


def _alive(pid):
    try:
        with open(f"/proc/{pid}/stat", encoding="utf-8") as f:
            state = f.read().split()[2]
    except OSError:
        return False
    return state != "Z"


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

    def fake_run(cmd, env, timeout, log=None, cancel=None, cancel_grace=0.0):
        seen["cmd"] = cmd
        return 0, False, False

    monkeypatch.setattr(tdl, "_run_cancellable", fake_run)
    return seen


def test_forward_default_options(monkeypatch, tmp_path):
    seen = _capture(monkeypatch)
    rc, timed_out, cancelled = tdl.forward(
        "part.json", "999", 7, {}, 10, str(tmp_path / "log"), dry_run=True
    )
    assert (rc, timed_out, cancelled) == (0, False, False)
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
    child_file = tmp_path / "child.pid"
    fake_tdl = bin_dir / "tdl"
    fake_tdl.write_text(
        "#!/bin/sh\n"
        "( trap '' TERM; sleep 30 ) &\n"
        'echo $! > "$CLONEGRAM_TEST_CHILD"\n'
        "sleep 30\n",
        encoding="utf-8",
    )
    fake_tdl.chmod(0o755)
    env = os.environ.copy()
    env["PATH"] = f"{bin_dir}:{env.get('PATH', '')}"
    env["CLONEGRAM_TEST_CHILD"] = str(child_file)
    started = time.monotonic()
    rc, timed_out, cancelled = tdl.forward(
        "part.json",
        "999",
        7,
        env,
        30,
        str(tmp_path / "log"),
        cancel=lambda: time.monotonic() - started >= 0.2,
        cancel_grace=0.3,
    )
    assert timed_out is False
    assert cancelled is True
    assert rc != 0
    assert time.monotonic() - started < 5
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline and not child_file.exists():
        time.sleep(0.05)
    assert child_file.exists()
    child = int(child_file.read_text(encoding="utf-8").strip())
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline and _alive(child):
        time.sleep(0.05)
    if _alive(child):
        try:
            os.kill(child, signal.SIGKILL)
        except OSError:
            pass
        raise AssertionError("child survived process group kill")


def test_forward_timeout_kills_process_group(tmp_path, monkeypatch):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake_tdl = bin_dir / "tdl"
    fake_tdl.write_text("#!/bin/sh\nsleep 30\n", encoding="utf-8")
    fake_tdl.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ.get('PATH', '')}")
    monkeypatch.setattr(tdl, "TIMEOUT_GRACE", 0.2)
    started = time.monotonic()
    rc, timed_out, cancelled = tdl.forward(
        "part.json",
        "999",
        7,
        os.environ.copy(),
        0.2,
        str(tmp_path / "log"),
    )
    assert (rc, timed_out, cancelled) == (124, True, False)
    assert time.monotonic() - started < 5


def test_forward_dry_run_is_cancellable(tmp_path, monkeypatch):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake_tdl = bin_dir / "tdl"
    fake_tdl.write_text("#!/bin/sh\nexec sleep 30\n", encoding="utf-8")
    fake_tdl.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ.get('PATH', '')}")
    started = time.monotonic()
    rc, timed_out, cancelled = tdl.forward(
        "part.json",
        "999",
        7,
        os.environ.copy(),
        30,
        None,
        dry_run=True,
        cancel=lambda: time.monotonic() - started >= 0.2,
        cancel_grace=0.2,
    )
    assert timed_out is False
    assert cancelled is True
    assert rc != 0
    assert time.monotonic() - started < 5
