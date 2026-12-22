import os
import signal
from types import SimpleNamespace

import pytest

from clonegram import paths, service


def test_pause_resume_files(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "PAUSE", str(tmp_path / "pause"))
    monkeypatch.setattr(paths, "PAUSED", str(tmp_path / "paused"))
    monkeypatch.setattr(paths, "AUTH_PAUSED", str(tmp_path / "auth-paused"))

    service.request_pause()
    assert (tmp_path / "pause").exists()
    service.resume()
    assert not (tmp_path / "pause").exists()


def test_auth_pause_marker_lifecycle(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "PAUSE", str(tmp_path / "pause"))
    monkeypatch.setattr(paths, "PAUSED", str(tmp_path / "paused"))
    monkeypatch.setattr(paths, "AUTH_PAUSED", str(tmp_path / "auth-paused"))
    marker_pid = os.getpid()
    monkeypatch.setattr(service, "pid", lambda: marker_pid)

    service.request_auth_pause()
    assert (tmp_path / "pause").exists()
    assert (tmp_path / "auth-paused").exists()
    assert (tmp_path / "paused").read_text(encoding="utf-8") == str(marker_pid)
    data = service.auth_paused()
    assert data["pid"] == marker_pid
    assert isinstance(data["ts"], int)

    (tmp_path / "paused").write_text("999999", encoding="utf-8")
    assert service.auth_paused() == {}
    (tmp_path / "paused").write_text(str(marker_pid), encoding="utf-8")
    monkeypatch.setattr(service, "pid", lambda: 999999)
    assert service.auth_paused() == {}

    service.resume()
    for name in ("pause", "paused", "auth-paused"):
        assert not (tmp_path / name).exists()


def test_pause_and_wait_already_auth_paused_converts_to_manual(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "PAUSE", str(tmp_path / "pause"))
    monkeypatch.setattr(paths, "PAUSED", str(tmp_path / "paused"))
    monkeypatch.setattr(paths, "AUTH_PAUSED", str(tmp_path / "auth-paused"))
    (tmp_path / "pause").write_text("", encoding="utf-8")
    (tmp_path / "paused").write_text("123", encoding="utf-8")
    (tmp_path / "auth-paused").write_text('{"pid": 123, "ts": 10}', encoding="utf-8")
    monkeypatch.setattr(service, "running", lambda: True)
    monkeypatch.setattr(service, "pid", lambda: 123)
    monkeypatch.setattr(service, "tdl_running", lambda: False)
    assert service.pause_and_wait(timeout=1) is True
    assert (tmp_path / "pause").exists()
    assert (tmp_path / "paused").exists()
    assert not (tmp_path / "auth-paused").exists()
    assert service.auth_paused() == {}


def test_manual_pause_removes_auth_marker(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "PAUSE", str(tmp_path / "pause"))
    monkeypatch.setattr(paths, "PAUSED", str(tmp_path / "paused"))
    monkeypatch.setattr(paths, "AUTH_PAUSED", str(tmp_path / "auth-paused"))
    (tmp_path / "auth-paused").write_text('{"pid": 1, "ts": 1}', encoding="utf-8")
    service.request_pause()
    assert (tmp_path / "pause").exists()
    assert not (tmp_path / "auth-paused").exists()
    assert service.auth_paused() == {}


def test_auth_paused_rejects_invalid_marker(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "PAUSE", str(tmp_path / "pause"))
    monkeypatch.setattr(paths, "PAUSED", str(tmp_path / "paused"))
    monkeypatch.setattr(paths, "AUTH_PAUSED", str(tmp_path / "auth-paused"))
    (tmp_path / "pause").write_text("", encoding="utf-8")
    (tmp_path / "paused").write_text(str(os.getpid()), encoding="utf-8")
    for text in ("{invalido", "[]", '{"pid": 1}', '{"pid": 1, "ts": "x"}'):
        (tmp_path / "auth-paused").write_text(text, encoding="utf-8")
        assert service.auth_paused() == {}


def test_pause_and_wait_not_running(monkeypatch):
    monkeypatch.setattr(service, "running", lambda: False)
    assert service.pause_and_wait() is False


def test_paused_matches_pid(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "PAUSED", str(tmp_path / "paused"))
    (tmp_path / "paused").write_text("123", encoding="utf-8")
    assert service._paused_matches(123) is True
    assert service._paused_matches(456) is False
    (tmp_path / "paused").write_text("invalido", encoding="utf-8")
    assert service._paused_matches(123) is False


def test_pid_requires_clonegram_worker_cmdline(tmp_path, monkeypatch):
    pid_path = tmp_path / "worker.pid"
    pid_path.write_text("123", encoding="utf-8")
    monkeypatch.setattr(paths, "PID", str(pid_path))
    for cmdline in (
        ["/usr/bin/python3", "-u", "-m", "clonegram", "worker"],
        ["/usr/local/bin/clonegram", "worker"],
        ["python3", "/opt/clonegram/__main__.py", "worker"],
    ):
        monkeypatch.setattr(service, "_cmdline", lambda value, c=cmdline: c)
        assert service.pid() == 123
    for cmdline in (
        ["/usr/bin/python3", "-m", "clonegram", "tui"],
        ["sleep", "123"],
        [],
    ):
        monkeypatch.setattr(service, "_cmdline", lambda value, c=cmdline: c)
        assert service.pid() is None
    pid_path.write_text("invalido", encoding="utf-8")
    assert service.pid() is None


def test_worker_tdl_pids_and_tdl_running(monkeypatch):
    calls = []
    monkeypatch.setattr(service, "pid", lambda: 123)

    def fake_run(args, timeout=10):
        calls.append(args)
        if "-P" in args:
            return _result(returncode=0, stdout="555\n777\n")
        return _result(returncode=0)

    monkeypatch.setattr(service, "_run", fake_run)
    assert service.worker_tdl_pids(123) == [555, 777]
    assert service.tdl_running() is True
    assert calls == [
        ["pgrep", "-P", "123", "-x", "tdl"],
        ["pgrep", "-P", "123", "-x", "tdl"],
    ]
    calls.clear()
    monkeypatch.setattr(service, "pid", lambda: None)
    assert service.tdl_running() is True
    assert calls == [["pgrep", "-x", "tdl"]]


def test_pause_timeout_uses_part_timeout(monkeypatch):
    monkeypatch.setenv("CLONEGRAM_PART_TIMEOUT", "60")
    assert service.pause_timeout() == 360
    monkeypatch.delenv("CLONEGRAM_PART_TIMEOUT")
    assert service.pause_timeout() == 3 * 3600 + 300


def test_pause_and_wait_default_uses_pause_timeout(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "PAUSE", str(tmp_path / "pause"))
    monkeypatch.setattr(paths, "PAUSED", str(tmp_path / "paused"))
    monkeypatch.setattr(service, "running", lambda: True)
    monkeypatch.setattr(service, "pid", lambda: 123)
    monkeypatch.setattr(service, "tdl_running", lambda: False)
    monkeypatch.setattr(service, "request_pause", lambda: None)
    monkeypatch.setattr(service, "pause_timeout", lambda: 0)
    monkeypatch.setattr(
        service.time,
        "sleep",
        lambda _: (_ for _ in ()).throw(AssertionError("não deveria dormir")),
    )
    with pytest.raises(TimeoutError):
        service.pause_and_wait()


def test_pause_and_wait_already_paused(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "PAUSE", str(tmp_path / "pause"))
    monkeypatch.setattr(paths, "PAUSED", str(tmp_path / "paused"))
    (tmp_path / "pause").write_text("", encoding="utf-8")
    (tmp_path / "paused").write_text("123", encoding="utf-8")
    monkeypatch.setattr(service, "running", lambda: True)
    monkeypatch.setattr(service, "pid", lambda: 123)
    monkeypatch.setattr(service, "tdl_running", lambda: False)
    assert service.pause_and_wait(timeout=1) is True


def test_stop_kills_captured_tdl_children(monkeypatch):
    calls = []
    monkeypatch.setattr(service, "systemd_active", lambda: False)
    monkeypatch.setattr(service, "pid", lambda: 99999999)
    monkeypatch.setattr(service, "worker_tdl_pids", lambda value: [555])
    monkeypatch.setattr(service, "tmux_active", lambda: False)
    monkeypatch.setattr(service, "_pid_is_tdl", lambda value: True)
    monkeypatch.setattr(
        service.os,
        "kill",
        lambda value, sig: calls.append(("kill", value, sig)),
    )
    monkeypatch.setattr(service.time, "sleep", lambda _: None)
    monkeypatch.setattr(service, "resume", lambda: None)
    assert service.stop() == 0
    assert ("kill", 99999999, signal.SIGTERM) in calls
    assert ("kill", 555, signal.SIGTERM) in calls
    assert ("kill", 555, signal.SIGKILL) in calls


def test_stop_without_own_worker_does_not_pkill(monkeypatch):
    calls = []
    monkeypatch.setattr(service, "systemd_active", lambda: False)
    monkeypatch.setattr(service, "pid", lambda: None)
    monkeypatch.setattr(service, "tmux_active", lambda: False)
    monkeypatch.setattr(service, "tdl_running", lambda: True)
    monkeypatch.setattr(
        service, "_run", lambda args, timeout=10: calls.append(args) or None
    )
    monkeypatch.setattr(service, "resume", lambda: None)
    assert service.stop() == 0
    assert calls == []


def test_stop_tmux_without_pid_does_not_pkill_tdl(monkeypatch):
    calls = []
    monkeypatch.setattr(service, "systemd_active", lambda: False)
    monkeypatch.setattr(service, "pid", lambda: None)
    monkeypatch.setattr(service, "tmux_active", lambda: True)
    monkeypatch.setattr(
        service, "_run", lambda args, timeout=10: calls.append(args) or None
    )
    monkeypatch.setattr(service, "resume", lambda: None)
    assert service.stop() == 0
    assert ["tmux", "kill-session", "-t", service.SESSION] in calls
    assert not any(call and call[0] == "pkill" for call in calls)


def test_start_rejects_active_tdl(monkeypatch):
    monkeypatch.setattr(service, "systemd_installed", lambda: True)
    monkeypatch.setattr(service, "systemd_active", lambda: False)
    monkeypatch.setattr(service, "tdl_running", lambda: True)
    assert service.start() == 1


def test_start_requires_active_service(monkeypatch):
    monkeypatch.setattr(service, "systemd_installed", lambda: True)
    monkeypatch.setattr(service, "tdl_running", lambda: False)
    monkeypatch.setattr(
        service,
        "_run",
        lambda args, timeout=10: SimpleNamespace(returncode=0),
    )
    monkeypatch.setattr(service, "systemd_active", lambda: False)
    monkeypatch.setattr(service.time, "sleep", lambda _: None)
    assert service.start() == 1


def _result(returncode=0, stdout="", stderr=""):
    return SimpleNamespace(returncode=returncode, stdout=stdout, stderr=stderr)


def test_is_enabled_and_unknown(monkeypatch):
    monkeypatch.setattr(service, "_run", lambda *a, **k: _result(stdout="enabled\n"))
    assert service.is_enabled() == "enabled"
    monkeypatch.setattr(service, "_run", lambda *a, **k: None)
    assert service.is_enabled() == "unknown"


def test_linger_enabled(monkeypatch):
    monkeypatch.setenv("USER", "u")
    for value, expected in (("yes", True), ("no", False), ("?", None)):
        monkeypatch.setattr(
            service, "_run", lambda *a, v=value, **k: _result(stdout=v + "\n")
        )
        assert service.linger_enabled() is expected


def test_enable_already_enabled(monkeypatch, capsys):
    calls = []
    monkeypatch.setattr(service, "systemd_installed", lambda: True)
    monkeypatch.setattr(service, "is_enabled", lambda: "enabled")
    monkeypatch.setattr(service, "linger_enabled", lambda: True)
    monkeypatch.setattr(service, "start", lambda: 7)
    monkeypatch.setattr(
        service, "_run", lambda args, timeout=10: calls.append(args) or _result()
    )
    assert service.enable(now=True) == 7
    assert calls == []
    assert "já habilitado" in capsys.readouterr().out


def test_enable_now_and_failure(monkeypatch):
    calls = []
    monkeypatch.setattr(service, "systemd_installed", lambda: True)
    monkeypatch.setattr(service, "is_enabled", lambda: "disabled")
    monkeypatch.setattr(service, "linger_enabled", lambda: True)
    monkeypatch.setattr(service, "start", lambda: 3)
    monkeypatch.setattr(
        service, "_run", lambda args, timeout=10: calls.append(args) or _result()
    )
    assert service.enable(now=True) == 3
    assert "enable" in calls[0] and service.UNIT in calls[0]

    monkeypatch.setattr(service, "start", lambda: 0)
    monkeypatch.setattr(
        service, "_run", lambda *a, **k: _result(returncode=1, stderr="masked")
    )
    assert service.enable() == 1


def test_disable_idempotent_and_now(monkeypatch, capsys):
    calls = []
    monkeypatch.setattr(service, "systemd_installed", lambda: True)
    monkeypatch.setattr(service, "is_enabled", lambda: "disabled")
    monkeypatch.setattr(service, "stop", lambda: 0)
    monkeypatch.setattr(
        service, "_run", lambda args, timeout=10: calls.append(args) or _result()
    )
    assert service.disable() == 0
    assert calls == []
    assert "já desabilitado" in capsys.readouterr().out

    monkeypatch.setattr(service, "is_enabled", lambda: "enabled")
    assert service.disable(now=True) == 0
    assert "disable" in calls[0] and service.UNIT in calls[0]


def test_service_state(monkeypatch):
    monkeypatch.setattr(service, "systemd_installed", lambda: False)
    state = service.service_state()
    assert state["installed"] is False
    assert state["active"] is False
    assert state["enabled"] == "unknown"

    monkeypatch.setattr(service, "systemd_installed", lambda: True)
    monkeypatch.setattr(service, "systemd_active", lambda: True)
    monkeypatch.setattr(service, "is_enabled", lambda: "enabled")
    monkeypatch.setattr(service, "linger_enabled", lambda: True)
    state = service.service_state()
    assert state == {
        "unit": service.UNIT,
        "installed": True,
        "active": True,
        "enabled": "enabled",
        "linger": True,
    }


def test_start_is_noop_when_active(monkeypatch):
    calls = []
    monkeypatch.setattr(service, "systemd_installed", lambda: True)
    monkeypatch.setattr(service, "systemd_active", lambda: True)
    monkeypatch.setattr(service, "tdl_running", lambda: True)
    monkeypatch.setattr(
        service, "_run", lambda args, timeout=10: calls.append(args) or _result()
    )
    assert service.start() == 0
    assert calls == []


def test_stop_systemd_resumes_only_on_success(monkeypatch):
    calls = []
    monkeypatch.setattr(service, "systemd_active", lambda: True)
    monkeypatch.setattr(service, "resume", lambda: calls.append("resume"))
    monkeypatch.setattr(service, "_run", lambda args, timeout=10: _result(returncode=0))
    assert service.stop() == 0
    assert calls == ["resume"]

    calls.clear()
    monkeypatch.setattr(
        service, "_run", lambda args, timeout=7200: _result(returncode=1)
    )
    assert service.stop() == 1
    assert calls == []


def test_stop_systemd_uses_bounded_timeout(monkeypatch):
    seen = []
    monkeypatch.setattr(service, "systemd_active", lambda: True)
    monkeypatch.setattr(service, "resume", lambda: None)
    monkeypatch.setattr(
        service,
        "_run",
        lambda args, timeout=10: seen.append((args, timeout)) or _result(),
    )
    assert service.stop() == 0
    assert seen[0][1] == service.SYSTEMD_STOP_TIMEOUT == 180


def test_stop_process_reports_alive_worker(monkeypatch):
    monkeypatch.setattr(service, "systemd_active", lambda: False)
    monkeypatch.setattr(service, "pid", lambda: 99999999)
    monkeypatch.setattr(service, "tmux_active", lambda: False)
    monkeypatch.setattr(service, "tdl_running", lambda: False)
    monkeypatch.setattr(service, "resume", lambda: None)
    monkeypatch.setattr(service.time, "sleep", lambda _: None)
    monkeypatch.setattr(service.os, "kill", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        service.os.path,
        "exists",
        lambda path: path == "/proc/99999999",
    )
    assert service.stop() == 1


def test_process_stop_wait_derives_from_grace(monkeypatch):
    monkeypatch.setenv("CLONEGRAM_STOP_GRACE", "45")
    assert service._process_stop_wait() == 60
    monkeypatch.setenv("CLONEGRAM_STOP_GRACE", "inf")
    assert service._process_stop_wait() == 30


def test_enabled_cache(monkeypatch):
    monkeypatch.setattr(service, "_CACHE", {})
    calls = []
    monkeypatch.setattr(service, "is_enabled", lambda: calls.append(1) or "enabled")
    assert service.is_enabled_cached(60) == "enabled"
    assert service.is_enabled_cached(60) == "enabled"
    assert calls == [1]
