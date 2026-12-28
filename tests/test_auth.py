import subprocess
from types import SimpleNamespace

from clonegram import auth, paths, service
from clonegram.lock import FileLock


def _paths(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "PAUSE", str(tmp_path / "pause"))
    monkeypatch.setattr(paths, "PAUSED", str(tmp_path / "paused"))
    monkeypatch.setattr(paths, "AUTH_PAUSED", str(tmp_path / "auth-paused"))
    monkeypatch.setattr(paths, "TDL_AUTH_LOCK", str(tmp_path / "tdl-auth.lock"))


def test_choose_login_type_defaults_and_choices():
    assert auth.choose_login_type(input_fn=lambda p: "", tty=True) == "qr"
    assert auth.choose_login_type(input_fn=lambda p: "1", tty=True) == "qr"
    assert auth.choose_login_type(input_fn=lambda p: "qr", tty=True) == "qr"
    assert auth.choose_login_type(input_fn=lambda p: "2", tty=True) == "code"
    assert auth.choose_login_type(input_fn=lambda p: "code", tty=True) == "code"
    assert auth.choose_login_type(input_fn=lambda p: "3", tty=True) == "desktop"
    assert auth.choose_login_type(input_fn=lambda p: "desktop", tty=True) == "desktop"
    assert auth.choose_login_type(input_fn=lambda p: "2", tty=False) == "qr"

    def eof(_prompt):
        raise EOFError

    assert auth.choose_login_type(input_fn=eof, tty=True) == "qr"


def test_choose_login_type_reprompts_invalid(capsys):
    answers = iter(["x", "2"])
    assert auth.choose_login_type(input_fn=lambda p: next(answers), tty=True) == "code"
    assert "invalid option" in capsys.readouterr().err


def test_check_session_success_and_failure(monkeypatch):
    calls = []
    monkeypatch.setattr(auth.shutil, "which", lambda name: "/bin/tdl")

    def ok(cmd, **kwargs):
        calls.append((cmd, kwargs))
        return SimpleNamespace(returncode=0, stdout="[]", stderr="")

    monkeypatch.setattr(auth.subprocess, "run", ok)
    assert auth.check_session(timeout=12) == (True, "")
    assert calls[0][0] == auth.VALIDATE_CMD
    assert calls[0][1]["timeout"] == 12
    assert "--reconnect-timeout" in calls[0][0]

    monkeypatch.setattr(
        auth.subprocess,
        "run",
        lambda cmd, **kwargs: SimpleNamespace(
            returncode=1, stdout="", stderr="Error: AUTH_KEY_UNREGISTERED"
        ),
    )
    ok_result, detail = auth.check_session()
    assert ok_result is False
    assert "AUTH_KEY_UNREGISTERED" in detail

    def timeout(cmd, **kwargs):
        raise subprocess.TimeoutExpired(cmd, kwargs["timeout"])

    monkeypatch.setattr(auth.subprocess, "run", timeout)
    ok_result, detail = auth.check_session(timeout=5)
    assert ok_result is False
    assert "timeout" in detail


def test_check_session_default_timeout(monkeypatch):
    monkeypatch.setattr(auth.shutil, "which", lambda name: "/bin/tdl")
    seen = {}

    def ok(cmd, **kwargs):
        seen.update(kwargs)
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(auth.subprocess, "run", ok)
    assert auth.check_session() == (True, "")
    assert auth.VALIDATE_TIMEOUT == 120
    assert seen["timeout"] == 120


def test_check_session_missing_tdl(monkeypatch):
    monkeypatch.setattr(auth.shutil, "which", lambda name: None)
    ok_result, detail = auth.check_session()
    assert ok_result is False
    assert "tdl" in detail


def _login_stubs(tmp_path, monkeypatch, login_rc=0, session_ok=True):
    _paths(tmp_path, monkeypatch)
    calls = []
    resumes = []
    monkeypatch.setattr(auth.shutil, "which", lambda name: "/bin/tdl")
    monkeypatch.setattr(service, "tdl_running", lambda: False)
    monkeypatch.setattr(service, "running", lambda: False)
    monkeypatch.setattr(
        service,
        "auth_paused",
        lambda: {"pid": 1, "ts": 10} if session_ok is not None else {},
    )
    monkeypatch.setattr(service, "resume", lambda: resumes.append("resume"))

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        if cmd[:2] == ["tdl", "login"]:
            return SimpleNamespace(returncode=login_rc)
        return SimpleNamespace(
            returncode=0 if session_ok else 1, stdout="", stderr="auth"
        )

    monkeypatch.setattr(auth.subprocess, "run", fake_run)
    return calls, resumes


def test_login_default_qr_resumes_auth_pause(tmp_path, monkeypatch, capsys):
    calls, resumes = _login_stubs(tmp_path, monkeypatch)
    assert auth.login(input_fn=lambda p: "", tty=True) == 0
    assert calls[0] == ["tdl", "login", "-T", "qr"]
    assert calls[1] == auth.VALIDATE_CMD
    assert resumes == ["resume"]
    out = capsys.readouterr().out
    assert "validating tdl session" in out
    assert "worker resumed" in out


def test_login_explicit_types(tmp_path, monkeypatch):
    calls, resumes = _login_stubs(tmp_path, monkeypatch)
    assert auth.login("code", tty=False) == 0
    assert calls[0] == ["tdl", "login", "-T", "code"]
    assert resumes == ["resume"]
    calls.clear()
    assert auth.login("desktop", tty=False) == 0
    assert calls[0] == ["tdl", "login", "-T", "desktop"]


def test_login_failure_does_not_validate_or_resume(tmp_path, monkeypatch, capsys):
    calls, resumes = _login_stubs(tmp_path, monkeypatch, login_rc=7)
    assert auth.login("qr", tty=False) == 7
    assert calls == [["tdl", "login", "-T", "qr"]]
    assert resumes == []
    assert "tdl login failed" in capsys.readouterr().err


def test_login_validation_failure_does_not_resume(tmp_path, monkeypatch, capsys):
    calls, resumes = _login_stubs(tmp_path, monkeypatch, session_ok=False)
    assert auth.login("qr", tty=False) == 1
    assert len(calls) == 2
    assert resumes == []
    assert "tdl chat ls failed" in capsys.readouterr().err


def test_login_manual_pause_is_preserved(tmp_path, monkeypatch, capsys):
    calls, resumes = _login_stubs(tmp_path, monkeypatch)
    monkeypatch.setattr(service, "auth_paused", lambda: {})
    (tmp_path / "pause").write_text("", encoding="utf-8")
    assert auth.login("qr", tty=False) == 0
    assert resumes == []
    assert "manual pause kept" in capsys.readouterr().out


def test_login_busy_worker_and_force(tmp_path, monkeypatch, capsys):
    calls, resumes = _login_stubs(tmp_path, monkeypatch)
    monkeypatch.setattr(service, "running", lambda: True)
    assert auth.login("qr", tty=False) == 1
    assert calls == []
    assert "worker is running" in capsys.readouterr().err

    assert auth.login("qr", force=True, tty=False) == 0
    assert calls[0] == ["tdl", "login", "-T", "qr"]

    calls.clear()
    monkeypatch.setattr(service, "tdl_running", lambda: True)
    assert auth.login("qr", force=True, tty=False) == 1
    assert calls == []
    assert "tdl process is running" in capsys.readouterr().err


def test_login_lock_conflict(tmp_path, monkeypatch, capsys):
    calls, resumes = _login_stubs(tmp_path, monkeypatch)
    lock = FileLock(paths.TDL_AUTH_LOCK)
    assert lock.acquire()
    try:
        assert auth.login("qr", tty=False) == 1
    finally:
        lock.release()
    assert calls == []
    assert "another tdl login/validation is running" in capsys.readouterr().err


def test_login_missing_tdl_and_invalid_type(tmp_path, monkeypatch, capsys):
    _paths(tmp_path, monkeypatch)
    monkeypatch.setattr(auth.shutil, "which", lambda name: None)
    assert auth.login("qr", tty=False) == 1
    assert "tdl not found" in capsys.readouterr().err
    assert auth.login("bad", tty=False) == 2
    assert "invalid login type" in capsys.readouterr().err


def test_login_no_pause_reports_valid_session(tmp_path, monkeypatch, capsys):
    calls, resumes = _login_stubs(tmp_path, monkeypatch)
    monkeypatch.setattr(service, "auth_paused", lambda: {})
    assert auth.login("qr", tty=False) == 0
    assert resumes == []
    assert "tdl session valid" in capsys.readouterr().out
