import json
import os
from types import SimpleNamespace

from tgclone import cli


def args(**kwargs):
    return SimpleNamespace(**kwargs)


def status(**overrides):
    data = {
        "running": True,
        "paused": False,
        "manager": "systemd",
        "pid": "1",
        "uptime": "1h",
        "sid": None,
        "part": None,
        "tmp": "",
        "done_parts": 1,
        "total_parts": 2,
        "done_bytes": 100,
        "total_bytes": 200,
        "percent": 50.0,
        "failed_parts": 0,
        "last": "",
    }
    data.update(overrides)
    return data


def test_valid_json_and_tail(tmp_path):
    path = tmp_path / "x.json"
    path.write_text(json.dumps({"ok": True}), encoding="utf-8")
    assert cli._valid_json(str(path)) is True
    assert cli._json(str(path), {}) == {"ok": True}
    bad = tmp_path / "bad.json"
    bad.write_text("{", encoding="utf-8")
    assert cli._valid_json(str(bad)) is False
    assert cli._json(str(bad), {"default": True}) == {"default": True}
    log = tmp_path / "log"
    log.write_text("a\nb\n", encoding="utf-8")
    assert cli._tail_line(str(log)) == "b"
    assert cli._tail_line(str(tmp_path / "missing")) == ""


def test_cmd_status_running_and_stopped(monkeypatch, capsys):
    monkeypatch.setattr(cli, "collect_status", lambda: status())
    assert cli.cmd_status(args(json=False)) == 0
    out = capsys.readouterr().out
    assert "RODANDO" in out
    assert "50.00%" in out

    monkeypatch.setattr(
        cli, "collect_status", lambda: status(running=False, paused=False)
    )
    assert cli.cmd_status(args(json=False)) == 1
    assert "PARADO" in capsys.readouterr().out

    monkeypatch.setattr(cli, "collect_status", lambda: status(paused=True))
    cli.cmd_status(args(json=False))
    assert "PAUSADO" in capsys.readouterr().out


def test_cmd_pause_wait(monkeypatch, capsys):
    called = []
    monkeypatch.setattr(cli.service, "request_pause", lambda: called.append(1))
    assert cli.cmd_pause(args(wait=False)) == 0
    assert called == [1]
    monkeypatch.setattr(cli.service, "pause_and_wait", lambda: True)
    assert cli.cmd_pause(args(wait=True)) == 0
    assert "worker pausado" in capsys.readouterr().out
    monkeypatch.setattr(cli.service, "pause_and_wait", lambda: False)
    assert cli.cmd_pause(args(wait=True)) == 0
    assert "não está rodando" in capsys.readouterr().out

    def timeout():
        raise TimeoutError("boom")

    monkeypatch.setattr(cli.service, "pause_and_wait", timeout)
    assert cli.cmd_pause(args(wait=True)) == 1
    assert "boom" in capsys.readouterr().err


def test_cmd_resume_and_with_pause(monkeypatch):
    calls = []
    monkeypatch.setattr(cli.service, "resume", lambda: calls.append("resume"))
    assert cli.cmd_resume(None) == 0
    assert calls == ["resume"]
    monkeypatch.setattr(cli.service, "pause_and_wait", lambda: True)
    assert cli._with_pause(lambda: 7) == 7
    assert calls == ["resume", "resume"]


def test_cmd_start_stop_restart(monkeypatch):
    calls = []
    monkeypatch.setattr(cli.worker, "run", lambda argv: calls.append(argv) or 3)
    assert cli.cmd_start(args(dry_run=True)) == 3
    assert calls == [["--dry-run"]]
    monkeypatch.setattr(cli.service, "start", lambda: 4)
    assert cli.cmd_start(args(dry_run=False)) == 4
    monkeypatch.setattr(cli.service, "stop", lambda: 5)
    assert cli.cmd_stop(None) == 5
    monkeypatch.setattr(cli.service, "stop", lambda: 0)
    assert cli.cmd_restart(None) == 4
    monkeypatch.setattr(cli.service, "stop", lambda: 1)
    assert cli.cmd_restart(None) == 1


def test_cmd_logs_missing(monkeypatch, capsys):
    monkeypatch.setattr(cli.paths, "LOG", "/tmp/definitely-missing-log")
    assert cli.cmd_logs(args(n=5, follow=False)) == 1
    assert "ausente" in capsys.readouterr().err


def test_cmd_worker(monkeypatch):
    calls = []
    monkeypatch.setattr(cli.worker, "run", lambda argv: calls.append(argv) or 0)
    assert cli.cmd_worker(args(once=True, dry_run=True)) == 0
    assert calls == [["--once", "--dry-run"]]


def test_cmd_verify_repair_deep_dispatch(monkeypatch):
    monkeypatch.setattr(cli, "_with_pause", lambda fn: fn())
    calls = []
    monkeypatch.setattr(cli.verify, "run", lambda sid: calls.append(("v", sid)) or 0)
    monkeypatch.setattr(
        cli.repair,
        "run",
        lambda sid, yes, force: calls.append(("r", sid, yes, force)) or 2,
    )
    monkeypatch.setattr(
        cli.deep,
        "run",
        lambda sid, mb, limit, all_: calls.append(("d", sid, mb, limit, all_)) or 3,
    )
    assert cli.cmd_verify(args(sid=1)) == 0
    assert cli.cmd_repair(args(sid=2, yes=True, force_extras=True)) == 2
    assert cli.cmd_deep(args(sid=3, max_mb=10, limit=2, all=True)) == 3
    assert calls == [("v", 1), ("r", 2, True, True), ("d", 3, 10, 2, True)]


def test_cmd_reset_no_restart(monkeypatch):
    calls = []
    monkeypatch.setattr(cli.service, "pause_and_wait", lambda: True)
    monkeypatch.setattr(cli.service, "resume", lambda: calls.append("resume"))
    monkeypatch.setattr(cli.reset, "run", lambda sid, yes, force: 0)
    assert cli.cmd_reset(args(sid=1, yes=True, force=False, no_restart=True)) == 0
    assert calls == []
    assert cli.cmd_reset(args(sid=1, yes=True, force=True, no_restart=False)) == 0
    assert calls == ["resume"]


def test_cmd_install_bootstrap_deploy(monkeypatch):
    calls = []
    monkeypatch.setattr(
        cli.install,
        "run",
        lambda *a: calls.append(("i", a)) or 0,
    )
    monkeypatch.setattr(cli, "_with_pause", lambda fn: fn())
    monkeypatch.setattr(
        cli.bootstrap,
        "run",
        lambda *a: calls.append(("b", a)) or 0,
    )
    monkeypatch.setattr(
        cli.deploy,
        "run",
        lambda *a: calls.append(("d", a)) or 0,
    )
    assert (
        cli.cmd_install(
            args(start=True, force=False, dry_run=True, unit_name="u", tmp_mode="disk")
        )
        == 0
    )
    assert (
        cli.cmd_bootstrap(
            args(force=True, skip_export=True, split=True, block_gb=1, block_mb=2)
        )
        == 0
    )
    assert (
        cli.cmd_deploy(args(runtime="docker", tmp_mode="disk", yes=True, dry_run=True))
        == 0
    )
    assert calls[0][0] == "i"
    assert calls[1] == ("b", (True, True, True, 1, 2))
    assert calls[2] == ("d", ("docker", "disk", True, True))


def test_main_no_tty_and_tty_deploy(monkeypatch, capsys):
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: False)
    assert cli.main([]) == 2
    assert "TTY" in capsys.readouterr().err
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(cli.deploy, "run", lambda: 11)
    assert cli.main([]) == 11


class FakeBot:
    def get_me(self):
        return {"ok": True, "result": {"username": "bot", "id": 1}}

    def get_chat(self):
        return {"ok": True, "result": {"is_forum": True, "title": "Destino"}}

    def get_member(self, _user_id):
        return {"ok": True, "result": {"status": "creator"}}


def test_cmd_doctor_reports_invalid_json(tmp_path, monkeypatch, capsys):
    env_file = tmp_path / "env"
    token_file = tmp_path / "token"
    env_file.write_text("TGCLONE_CHAT_ID=-1001\n", encoding="utf-8")
    token_file.write_text("token", encoding="utf-8")
    os.chmod(env_file, 0o600)
    os.chmod(token_file, 0o600)
    for name in ("manifest", "topics", "state", "sigs"):
        (tmp_path / name).write_text("invalido", encoding="utf-8")

    monkeypatch.setattr(cli, "HOME", str(tmp_path))
    monkeypatch.setattr(cli.paths, "BASE", str(tmp_path))
    monkeypatch.setattr(cli.paths, "MANIFEST", str(tmp_path / "manifest"))
    monkeypatch.setattr(cli.paths, "TOPICS", str(tmp_path / "topics"))
    monkeypatch.setattr(cli.paths, "STATE", str(tmp_path / "state"))
    monkeypatch.setattr(cli.paths, "SIGS", str(tmp_path / "sigs"))
    monkeypatch.setattr(cli.paths, "LOCK", str(tmp_path / "worker.lock"))
    monkeypatch.setattr(cli.config, "env_file_path", lambda: str(env_file))
    monkeypatch.setattr(cli.config, "chat_id", lambda: -1001)
    monkeypatch.setattr(cli.config, "raw_chat_id", lambda: -1001)
    monkeypatch.setenv("TGCLONE_BOT_TOKEN_FILE", str(token_file))
    monkeypatch.setattr(cli.shutil, "which", lambda binary: "/bin/" + binary)
    monkeypatch.setattr(
        cli.shutil,
        "disk_usage",
        lambda _path: SimpleNamespace(free=10**12),
    )
    monkeypatch.setattr(
        cli,
        "_run",
        lambda _args, timeout=10: SimpleNamespace(
            returncode=0, stdout="Version: 0.20.4\n"
        ),
    )
    monkeypatch.setattr(cli.Bot, "from_file", staticmethod(lambda *_args: FakeBot()))
    assert cli.cmd_doctor(args()) == 1
    out = capsys.readouterr().out
    assert "inválido" in out
    assert "resultado: 4 falha(s)" in out
