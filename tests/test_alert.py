import json
import os
import time

import pytest

from clonegram import alert, config, paths, state
from clonegram.lock import FileLock
from clonegram.telegram.bot import Bot

NOW = 1_000_000


@pytest.fixture(autouse=True)
def _isolate_auth_paths(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "PAUSE", str(tmp_path / "pause"))
    monkeypatch.setattr(paths, "PAUSED", str(tmp_path / "paused"))
    monkeypatch.setattr(paths, "AUTH_PAUSED", str(tmp_path / "auth-paused"))
    monkeypatch.setattr(paths, "TDL_AUTH_LOCK", str(tmp_path / "tdl-auth.lock"))


def snap(**overrides):
    data = {
        "now": NOW,
        "failed": 0,
        "done": 10,
        "done_ts": NOW - 60,
        "enabled": "enabled",
        "installed": True,
        "active": True,
        "paused": False,
        "auth": "",
        "last_line": "line",
        "disk_free": 100 << 30,
        "disk_total": 500 << 30,
        "disk_pct": 20.0,
    }
    data.update(overrides)
    return data


def test_conditions_down_auth_stalled():
    assert alert.conditions(snap(active=False), NOW)["down"] is True
    assert alert.conditions(snap(active=False, paused=True), NOW)["down"] is False
    assert alert.conditions(snap(enabled="disabled"), NOW)["down"] is False
    assert alert.conditions(snap(auth="not authorized"), NOW)["auth"] is True
    stalled = alert.conditions(snap(done_ts=NOW - alert.STALL_SECONDS - 1), NOW)
    assert stalled["stalled"] is True
    assert alert.conditions(snap(done_ts=0), NOW)["stalled"] is False


def test_conditions_completed_suppresses_down_and_stalled():
    assert alert.conditions(snap(active=False, completed=True), NOW)["down"] is False
    stalled = snap(completed=True, done_ts=NOW - alert.STALL_SECONDS - 1)
    assert alert.conditions(stalled, NOW)["stalled"] is False
    exhausted = snap(active=False, completed=False)
    assert alert.conditions(exhausted, NOW)["down"] is True


def test_conditions_disk():
    low_free = alert.conditions(snap(disk_free=5 << 30, disk_pct=50.0), NOW)
    assert low_free["disk"] is True
    low_pct = alert.conditions(snap(disk_free=50 << 30, disk_pct=5.0), NOW)
    assert low_pct["disk"] is True
    ok = alert.conditions(snap(disk_free=50 << 30, disk_pct=20.0), NOW)
    assert ok["disk"] is False
    unknown = alert.conditions(snap(disk_free=None, disk_pct=0.0), NOW)
    assert unknown["disk"] is False


def test_evaluate_disk_cooldown_and_recovery():
    prev = {"sent": {}, "active": {}, "last": {}}
    assert alert.evaluate(snap(disk_free=5 << 30, disk_pct=1.0), prev, NOW) == ["disk"]
    prev = {
        "sent": {"disk": NOW},
        "active": {"disk": True},
        "last": {},
    }
    assert alert.evaluate(snap(disk_free=5 << 30, disk_pct=1.0), prev, NOW) == []
    assert alert.evaluate(snap(disk_free=50 << 30, disk_pct=20.0), prev, NOW) == [
        "recovered:disk"
    ]


def test_evaluate_cooldown_and_recovery():
    prev = {"sent": {}, "active": {}, "last": {}}
    rules = alert.evaluate(snap(active=False), prev, NOW)
    assert rules == ["down"]

    prev = {"sent": {"down": NOW}, "active": {"down": True}, "last": {}}
    assert alert.evaluate(snap(active=False), prev, NOW) == []
    assert alert.evaluate(snap(active=True), prev, NOW) == ["recovered:down"]


def test_evaluate_auth_suppresses_failures():
    prev = {"sent": {}, "active": {}, "last": {"failed": 0}}
    rules = alert.evaluate(snap(auth="not authorized", failed=50), prev, NOW)
    assert "auth" in rules
    assert "failures" not in rules


def test_evaluate_failures_delta():
    prev = {"sent": {}, "active": {}, "last": {"failed": 10}}
    assert alert.evaluate(snap(failed=15), prev, NOW) == ["failures"]
    prev = {"sent": {"failures": NOW}, "active": {}, "last": {"failed": 0}}
    assert alert.evaluate(snap(failed=50), prev, NOW) == []
    prev = {"sent": {}, "active": {}, "last": {}}
    assert alert.evaluate(snap(failed=100), prev, NOW) == []


def test_format_message():
    text = alert.format_message(
        snap(auth="not authorized", failed=5, done=10),
        ["auth", "recovered:down"],
    )
    assert "UNAUTHORIZED" in text
    assert "clonegram login" in text
    assert "recovered (down)" in text
    assert "Progress: 10 parts, 5 failures" in text


def test_format_message_disk():
    text = alert.format_message(
        snap(disk_free=5 << 30, disk_total=100 << 30, disk_pct=5.0),
        ["disk"],
    )
    assert "low disk space" in text
    assert "5.0 GiB of 100.0 GiB" in text


def test_alert_unit_text_separates_repo_and_base(monkeypatch):
    monkeypatch.setattr(alert, "REPO", "/repo")
    monkeypatch.setattr(alert.paths, "BASE", "/data")
    text = alert._unit_text(alert.SERVICE_TEMPLATE)
    assert "WorkingDirectory=/repo" in text
    assert "Environment=CLONEGRAM_DIR=/data" in text


def test_format_message_failed_exhausted():
    text = alert.format_message(
        snap(worker_state={"state": "failed_exhausted"}),
        ["down"],
    )
    assert "worker STOPPED" in text
    assert "exhausted attempts" in text


def test_snapshot_disk(monkeypatch, tmp_path):
    monkeypatch.setattr(alert, "load_state", lambda path: {})
    monkeypatch.setattr(alert.service, "is_enabled", lambda: "enabled")
    monkeypatch.setattr(alert.service, "systemd_installed", lambda: True)
    monkeypatch.setattr(alert.service, "running", lambda: True)
    monkeypatch.setattr(alert, "auth_error", lambda: "")
    monkeypatch.setattr(alert, "_last_line", lambda path: "")
    monkeypatch.setattr(paths, "PAUSE", str(tmp_path / "pause"))
    monkeypatch.setattr(paths, "PAUSED", str(tmp_path / "paused"))

    class Usage:
        total = 100 << 30
        used = 95 << 30
        free = 5 << 30

    monkeypatch.setattr(alert.shutil, "disk_usage", lambda path: Usage())
    result = alert.snapshot(now=NOW)
    assert result["disk_free"] == 5 << 30
    assert result["disk_total"] == 100 << 30
    assert result["disk_pct"] == 5.0


def test_snapshot_completed_from_worker_state(monkeypatch, tmp_path):
    manifest = tmp_path / "parts2-manifest.json"
    manifest.write_text("[]", encoding="utf-8")
    monkeypatch.setattr(paths, "MANIFEST", str(manifest))
    monkeypatch.setattr(alert, "load_state", lambda path: {})
    monkeypatch.setattr(alert.service, "is_enabled", lambda: "enabled")
    monkeypatch.setattr(alert.service, "systemd_installed", lambda: True)
    monkeypatch.setattr(alert.service, "running", lambda: False)
    monkeypatch.setattr(alert, "auth_error", lambda: "")
    monkeypatch.setattr(alert, "_last_line", lambda path: "")
    monkeypatch.setattr(paths, "PAUSE", str(tmp_path / "pause"))
    monkeypatch.setattr(paths, "PAUSED", str(tmp_path / "paused"))
    worker_state = tmp_path / "worker-state.json"
    worker_state.write_text(
        json.dumps(
            {
                "state": "complete",
                "manifest": list(state.stamp(manifest)),
                "ts": NOW,
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(paths, "WORKER_STATE", str(worker_state))

    class Usage:
        total = 100 << 30
        used = 50 << 30
        free = 50 << 30

    monkeypatch.setattr(alert.shutil, "disk_usage", lambda path: Usage())
    result = alert.snapshot(now=NOW)
    assert result["completed"] is True
    assert alert.conditions(result, NOW)["down"] is False

    manifest.write_text('[{"sid": 1}]', encoding="utf-8")
    stale = alert.snapshot(now=NOW)
    assert stale["completed"] is False
    assert stale["worker_state"] == {}
    assert alert.conditions(stale, NOW)["down"] is True


def test_evaluate_recovered_when_completed():
    prev = {"sent": {"down": NOW}, "active": {"down": True}, "last": {}}
    assert alert.evaluate(snap(active=False, completed=True), prev, NOW) == [
        "recovered:down"
    ]
    prev = {"sent": {"stalled": NOW}, "active": {"stalled": True}, "last": {}}
    stalled = snap(
        active=True,
        completed=True,
        done_ts=NOW - alert.STALL_SECONDS - 1,
    )
    assert alert.evaluate(stalled, prev, NOW) == ["recovered:stalled"]


def test_auth_error_detects_latest_log(tmp_path, monkeypatch):
    logs = tmp_path / "forward-logs"
    logs.mkdir()
    (logs / "1-1.log").write_text("ok\n", encoding="utf-8")
    (logs / "2-1.log").write_text(
        "Error: not authorized. please login first\n", encoding="utf-8"
    )
    monkeypatch.setattr(paths, "LOG_DIR", str(logs))
    monkeypatch.setattr(paths, "LOG", str(tmp_path / "missing.log"))
    assert "not authorized" in alert.auth_error()


def test_auth_error_detects_latest_compressed_log(tmp_path, monkeypatch):
    import gzip
    import os

    logs = tmp_path / "forward-logs"
    logs.mkdir()
    plain = logs / "1-1.log"
    plain.write_text("ok\n", encoding="utf-8")
    compressed = logs / "2-1.log.gz"
    with gzip.open(compressed, "wb") as handle:
        handle.write(b"Error: not authorized. please login first\n")
    os.utime(plain, (100, 100))
    os.utime(compressed, (200, 200))
    monkeypatch.setattr(paths, "LOG_DIR", str(logs))
    monkeypatch.setattr(paths, "LOG", str(tmp_path / "missing.log"))
    assert "not authorized" in alert.auth_error()


def test_auth_error_missing_logs_returns_empty(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "LOG_DIR", str(tmp_path / "missing-logs"))
    monkeypatch.setattr(paths, "LOG", str(tmp_path / "missing.log"))
    monkeypatch.setattr(paths, "PAUSE", str(tmp_path / "missing-pause"))
    monkeypatch.setattr(paths, "PAUSED", str(tmp_path / "missing-paused"))
    assert alert.auth_error() == ""
    assert alert._last_line(paths.LOG) == ""


def test_auth_error_ignores_symlinks_and_dangling_entries(tmp_path, monkeypatch):
    logs = tmp_path / "forward-logs"
    logs.mkdir()
    outside = tmp_path / "outside.log"
    outside.write_text("Error: not authorized\n", encoding="utf-8")
    os.symlink(outside, logs / "evil.log.gz")
    os.symlink(logs / "missing.log.gz", logs / "dangling.log")
    (logs / "good.log").write_text("ok\n", encoding="utf-8")
    monkeypatch.setattr(paths, "LOG_DIR", str(logs))
    monkeypatch.setattr(paths, "LOG", str(tmp_path / "missing.log"))
    assert alert.auth_error() == ""


def test_auth_error_ignores_old_stdout_when_running(tmp_path, monkeypatch):
    logs = tmp_path / "forward-logs"
    logs.mkdir()
    (logs / "1-1.log").write_text("ok\n", encoding="utf-8")
    run_log = tmp_path / "forward-run.log"
    run_log.write_text(
        "auth lost: AUTH_KEY_UNREGISTERED; pausing worker\n", encoding="utf-8"
    )
    monkeypatch.setattr(paths, "LOG_DIR", str(logs))
    monkeypatch.setattr(paths, "LOG", str(run_log))
    monkeypatch.setattr(paths, "PAUSE", str(tmp_path / "pause"))
    monkeypatch.setattr(paths, "PAUSED", str(tmp_path / "paused"))
    assert alert.auth_error() == ""
    (tmp_path / "pause").write_text("", encoding="utf-8")
    assert "AUTH_KEY_UNREGISTERED" in alert.auth_error()


def test_state_roundtrip(tmp_path):
    path = tmp_path / "alert.json"
    alert.save_state_file({"sent": {"auth": 1}}, path=str(path))
    assert alert.load_state_file(str(path)) == {"sent": {"auth": 1}}
    path.write_text("{", encoding="utf-8")
    assert alert.load_state_file(str(path)) == {}


def _fake_env(monkeypatch, chat=42, thread=0):
    monkeypatch.setattr(config, "load_env_file", lambda path=None: None)
    monkeypatch.setattr(config, "alert_chat_id", lambda: chat)
    monkeypatch.setattr(config, "alert_thread_id", lambda: thread)


class FakeBot:
    sent = []
    ok = True

    def __init__(self, *args, **kwargs):
        pass

    @classmethod
    def from_file(cls, path, chat_id=None):
        return cls()

    def send_message(self, text, chat_id=None, thread_id=None):
        self.sent.append((text, chat_id, thread_id))
        return {"ok": self.ok, "description": "" if self.ok else "boom"}


def test_check_dry_run(monkeypatch, capsys):
    monkeypatch.setattr(config, "load_env_file", lambda path=None: None)
    monkeypatch.setattr(alert, "snapshot", lambda now=None: snap(auth="not authorized"))
    monkeypatch.setattr(alert, "load_state_file", lambda path=None: {})
    assert alert.check(dry_run=True) == 0
    assert "UNAUTHORIZED" in capsys.readouterr().out


def test_check_sends_and_saves(monkeypatch, tmp_path):
    FakeBot.sent = []
    FakeBot.ok = True
    _fake_env(monkeypatch)
    monkeypatch.setattr(paths, "ALERT_STATE", str(tmp_path / "alert.json"))
    monkeypatch.setattr(alert, "Bot", FakeBot)
    monkeypatch.setattr(alert, "snapshot", lambda now=None: snap(auth="not authorized"))
    monkeypatch.setattr(alert, "load_state_file", lambda path=None: {})
    assert alert.check() == 0
    assert FakeBot.sent
    state = json.loads((tmp_path / "alert.json").read_text(encoding="utf-8"))
    assert state["sent"]["auth"] > 0
    assert state["active"]["auth"] is True


def test_check_send_failure_does_not_save(monkeypatch, tmp_path):
    FakeBot.sent = []
    FakeBot.ok = False
    _fake_env(monkeypatch)
    monkeypatch.setattr(paths, "ALERT_STATE", str(tmp_path / "alert.json"))
    monkeypatch.setattr(alert, "Bot", FakeBot)
    monkeypatch.setattr(alert, "snapshot", lambda now=None: snap(auth="not authorized"))
    monkeypatch.setattr(alert, "load_state_file", lambda path=None: {})
    assert alert.check() == 1
    assert not (tmp_path / "alert.json").exists()


def test_setup_dm(monkeypatch, tmp_path):
    class SetupBot(FakeBot):
        def get_updates(self, limit=100):
            return {
                "ok": True,
                "result": [
                    {
                        "message": {
                            "chat": {"id": 42, "type": "private", "username": "u"}
                        }
                    }
                ],
            }

    updates = {}
    monkeypatch.setattr(alert, "Bot", SetupBot)
    monkeypatch.setenv("CLONEGRAM_ALERT_CHAT_ID", "")
    monkeypatch.setenv("CLONEGRAM_ALERT_THREAD_ID", "")
    monkeypatch.setattr(
        config, "update_env", lambda values, remove=(): updates.update(values)
    )
    monkeypatch.setattr(config, "load_env_file", lambda path=None: None)
    assert alert.setup() == 0
    assert updates["CLONEGRAM_ALERT_CHAT_ID"] == "42"


def test_setup_no_start(monkeypatch, capsys):
    class SetupBot(FakeBot):
        def get_updates(self, limit=100):
            return {"ok": True, "result": []}

        def get_me(self):
            return {"ok": True, "result": {"username": "my_bot"}}

    monkeypatch.setattr(alert, "Bot", SetupBot)
    monkeypatch.setenv("CLONEGRAM_ALERT_CHAT_ID", "")
    monkeypatch.setattr(config, "load_env_file", lambda path=None: None)
    assert alert.setup() == 1
    assert "t.me/my_bot" in capsys.readouterr().err


def test_setup_forum(monkeypatch):
    class SetupBot(FakeBot):
        def create_topic(self, name, chat_id=None):
            return {"ok": True, "result": {"message_thread_id": 7}}

    updates = {}
    monkeypatch.setattr(alert, "Bot", SetupBot)
    monkeypatch.setattr(config, "load_env_file", lambda path=None: None)
    monkeypatch.setattr(config, "chat_id", lambda: 999)
    monkeypatch.setattr(
        config, "update_env", lambda values, remove=(): updates.update(values)
    )
    assert alert.setup(forum=True) == 0
    assert updates == {
        "CLONEGRAM_ALERT_CHAT_ID": "999",
        "CLONEGRAM_ALERT_THREAD_ID": "7",
    }


def test_bot_send_and_updates(monkeypatch):
    calls = []

    def fake_call(method, params=None):
        calls.append((method, params))
        return {"ok": True}

    bot = Bot("token", 1)
    monkeypatch.setattr(bot, "call", fake_call)
    bot.send_message("x", thread_id=5)
    bot.get_updates(offset=3)
    assert calls[0][0] == "sendMessage"
    assert calls[0][1]["message_thread_id"] == "5"
    assert calls[1][0] == "getUpdates"
    assert calls[1][1]["offset"] == 3


def test_install_writes_units(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(alert, "UNIT_DIR", str(tmp_path))
    monkeypatch.setattr(
        alert, "_systemctl", lambda *args: calls.append(args) or (True, "")
    )
    monkeypatch.setattr(config, "load_env_file", lambda path=None: None)
    monkeypatch.setenv("CLONEGRAM_ALERT_CHAT_ID", "42")
    assert alert.install() == 0
    service = (tmp_path / "clonegram-alert.service").read_text(encoding="utf-8")
    timer = (tmp_path / "clonegram-alert.timer").read_text(encoding="utf-8")
    assert "alert check" in service
    assert "OnUnitActiveSec=5min" in timer
    assert ("enable", "--now", "clonegram-alert.timer") in calls


def test_uninstall_removes_units(monkeypatch, tmp_path):
    monkeypatch.setattr(alert, "UNIT_DIR", str(tmp_path))
    for name in ("clonegram-alert.service", "clonegram-alert.timer"):
        (tmp_path / name).write_text("x", encoding="utf-8")
    monkeypatch.setattr(alert, "_systemctl", lambda *args: (True, ""))
    assert alert.uninstall() == 0
    assert not (tmp_path / "clonegram-alert.service").exists()
    assert not (tmp_path / "clonegram-alert.timer").exists()


def test_uninstall_absent_units_is_idempotent(monkeypatch, tmp_path, capsys):
    calls = []
    monkeypatch.setattr(alert, "UNIT_DIR", str(tmp_path))
    monkeypatch.setattr(
        alert, "_systemctl", lambda *args: calls.append(args) or (False, "boom")
    )
    assert alert.uninstall() == 0
    assert calls == []
    assert "alert timer removed" in capsys.readouterr().out


def test_check_without_chat_does_not_fail(monkeypatch, tmp_path, capsys):
    _fake_env(monkeypatch, chat=0)
    monkeypatch.setattr(paths, "ALERT_STATE", str(tmp_path / "alert.json"))
    monkeypatch.setattr(alert, "snapshot", lambda now=None: snap(auth="not authorized"))
    monkeypatch.setattr(alert, "load_state_file", lambda path=None: {})
    assert alert.check() == 0
    assert "alert chat not configured" in capsys.readouterr().out
    assert not (tmp_path / "alert.json").exists()


def test_check_lock_conflict(monkeypatch, tmp_path, capsys):
    import fcntl

    FakeBot.sent = []
    FakeBot.ok = True
    _fake_env(monkeypatch)
    state_path = tmp_path / "alert-state.json"
    monkeypatch.setattr(paths, "ALERT_STATE", str(state_path))
    monkeypatch.setattr(alert, "Bot", FakeBot)
    monkeypatch.setattr(alert, "snapshot", lambda now=None: snap(auth="not authorized"))
    monkeypatch.setattr(alert, "load_state_file", lambda path=None: {})
    lock_path = tmp_path / "alert-state.json.lock"
    with open(lock_path, "w", encoding="utf-8") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert alert.check() == 1
        assert FakeBot.sent == []
        assert not state_path.exists()
    assert "another alert check is running" in capsys.readouterr().err
    assert alert.check() == 0
    assert FakeBot.sent
    assert state_path.exists()


class ResumeBot:
    updates = []
    sent = []
    offsets = []

    def __init__(self, *args, **kwargs):
        pass

    @classmethod
    def from_file(cls, path, chat_id=None):
        return cls()

    def get_updates(self, offset=None, limit=100, timeout=0):
        type(self).offsets.append(offset)
        return {"ok": True, "result": list(type(self).updates)}

    def send_message(self, text, chat_id=None, thread_id=None):
        type(self).sent.append((text, chat_id, thread_id))
        return {"ok": True}


def _resume_update(update_id=10, chat_id=42, date=1001, text="/resume"):
    return {
        "update_id": update_id,
        "message": {
            "date": date,
            "chat": {"id": chat_id, "type": "private"},
            "text": text,
        },
    }


def _auth_env(monkeypatch, tmp_path, updates=None, snap_auth="not authorized"):
    resumes = []
    _fake_env(monkeypatch, chat=42, thread=0)
    state_path = tmp_path / "alert.json"
    monkeypatch.setattr(paths, "ALERT_STATE", str(state_path))
    monkeypatch.setattr(alert, "Bot", ResumeBot)
    ResumeBot.updates = list(updates or [])
    ResumeBot.sent = []
    ResumeBot.offsets = []
    monkeypatch.setattr(
        alert,
        "snapshot",
        lambda now=None: snap(auth=snap_auth, done_ts=int(time.time())),
    )
    monkeypatch.setattr(alert.service, "auth_paused", lambda: {"pid": 1, "ts": 1000})
    monkeypatch.setattr(alert.service, "resume", lambda: resumes.append("resume"))
    monkeypatch.setattr(alert.auth, "check_session", lambda: (True, ""))
    return resumes


def test_check_auth_resume_command(monkeypatch, tmp_path, capsys):
    resumes = _auth_env(monkeypatch, tmp_path, updates=[_resume_update()])
    state_path = tmp_path / "alert.json"
    state_path.write_text(json.dumps({"auth_offset": 7}), encoding="utf-8")
    assert alert.check() == 0
    assert ResumeBot.offsets == [7]
    assert resumes == ["resume"]
    assert len(ResumeBot.sent) == 1
    assert "worker resumed" in ResumeBot.sent[0][0]
    assert ResumeBot.sent[0][1:] == (42, None)
    saved = json.loads(state_path.read_text(encoding="utf-8"))
    assert saved["auth_offset"] == 11
    assert "alert sent" not in capsys.readouterr().out


def test_check_auth_ignores_wrong_chat_old_or_other_text(monkeypatch, tmp_path):
    updates = [
        _resume_update(1, chat_id=99),
        _resume_update(2, date=999),
        _resume_update(3, text="/start"),
    ]
    resumes = _auth_env(monkeypatch, tmp_path, updates=updates, snap_auth="")
    calls = []
    monkeypatch.setattr(
        alert.auth, "check_session", lambda: calls.append(1) or (True, "")
    )
    assert alert.check() == 0
    assert resumes == []
    assert calls == []
    assert ResumeBot.sent == []
    saved = json.loads((tmp_path / "alert.json").read_text(encoding="utf-8"))
    assert saved["auth_offset"] == 4


def test_check_auth_resume_command_with_bot_suffix():
    assert alert._resume_command("/resume@my_bot") is True
    assert alert._resume_command("/resume") is True
    assert alert._resume_command("/start") is False
    assert alert._resume_command("") is False


def test_check_skips_auth_polling_without_pause(monkeypatch, tmp_path):
    resumes = _auth_env(
        monkeypatch,
        tmp_path,
        updates=[_resume_update()],
        snap_auth="",
    )
    monkeypatch.setattr(alert.service, "auth_paused", lambda: {})
    assert alert.check() == 0
    assert ResumeBot.offsets == []
    assert resumes == []


def test_check_dry_run_skips_auth_polling(monkeypatch, tmp_path, capsys):
    _auth_env(monkeypatch, tmp_path, updates=[_resume_update()])
    monkeypatch.setattr(
        alert.service,
        "auth_paused",
        lambda: (_ for _ in ()).throw(AssertionError("should not query auth")),
    )
    assert alert.check(dry_run=True) == 0
    assert ResumeBot.offsets == []
    assert "UNAUTHORIZED" in capsys.readouterr().out


def test_check_auth_validation_failure_replies_and_keeps_paused(monkeypatch, tmp_path):
    resumes = _auth_env(
        monkeypatch,
        tmp_path,
        updates=[_resume_update()],
        snap_auth="not authorized",
    )
    monkeypatch.setattr(alert.auth, "check_session", lambda: (False, "401"))
    assert alert.check() == 0
    assert resumes == []
    assert len(ResumeBot.sent) == 1
    assert "still unauthorized" in ResumeBot.sent[0][0]
    saved = json.loads((tmp_path / "alert.json").read_text(encoding="utf-8"))
    assert saved["auth_offset"] == 11


def test_check_auth_manual_pause_during_polling_is_preserved(monkeypatch, tmp_path):
    resumes = _auth_env(
        monkeypatch,
        tmp_path,
        updates=[_resume_update()],
        snap_auth="",
    )
    (tmp_path / "pause").write_text("", encoding="utf-8")
    (tmp_path / "paused").write_text("1", encoding="utf-8")
    calls = {"n": 0}

    def auth_paused():
        calls["n"] += 1
        return {"pid": 1, "ts": 1000} if calls["n"] == 1 else {}

    monkeypatch.setattr(alert.service, "auth_paused", auth_paused)
    session_calls = []
    monkeypatch.setattr(
        alert.auth,
        "check_session",
        lambda: session_calls.append(1) or (True, ""),
    )
    assert alert.check() == 0
    assert session_calls == []
    assert resumes == []
    assert len(ResumeBot.sent) == 1
    assert "manual pause kept" in ResumeBot.sent[0][0]
    saved = json.loads((tmp_path / "alert.json").read_text(encoding="utf-8"))
    assert saved["auth_offset"] == 11


def test_check_auth_manual_pause_during_validation_is_preserved(monkeypatch, tmp_path):
    resumes = _auth_env(
        monkeypatch,
        tmp_path,
        updates=[_resume_update()],
        snap_auth="",
    )
    calls = {"n": 0}

    def auth_paused():
        calls["n"] += 1
        return {"pid": 1, "ts": 1000} if calls["n"] <= 2 else {}

    monkeypatch.setattr(alert.service, "auth_paused", auth_paused)

    def check_session():
        (tmp_path / "pause").write_text("", encoding="utf-8")
        (tmp_path / "paused").write_text("1", encoding="utf-8")
        return True, ""

    monkeypatch.setattr(alert.auth, "check_session", check_session)
    assert alert.check() == 0
    assert resumes == []
    assert len(ResumeBot.sent) == 1
    assert "manual pause kept" in ResumeBot.sent[0][0]
    saved = json.loads((tmp_path / "alert.json").read_text(encoding="utf-8"))
    assert saved["auth_offset"] == 11


def test_check_auth_already_resumed_during_polling(monkeypatch, tmp_path):
    resumes = _auth_env(
        monkeypatch,
        tmp_path,
        updates=[_resume_update()],
        snap_auth="",
    )
    calls = {"n": 0}

    def auth_paused():
        calls["n"] += 1
        return {"pid": 1, "ts": 1000} if calls["n"] == 1 else {}

    monkeypatch.setattr(alert.service, "auth_paused", auth_paused)
    session_calls = []
    monkeypatch.setattr(
        alert.auth,
        "check_session",
        lambda: session_calls.append(1) or (True, ""),
    )
    assert alert.check() == 0
    assert session_calls == []
    assert resumes == []
    assert len(ResumeBot.sent) == 1
    assert "has already been resumed" in ResumeBot.sent[0][0]
    saved = json.loads((tmp_path / "alert.json").read_text(encoding="utf-8"))
    assert saved["auth_offset"] == 11


def test_check_auth_reply_failure_preserves_failed_update(
    monkeypatch, tmp_path, capsys
):
    resumes = _auth_env(
        monkeypatch,
        tmp_path,
        updates=[_resume_update()],
        snap_auth="",
    )
    monkeypatch.setattr(alert.auth, "check_session", lambda: (False, "401"))
    monkeypatch.setattr(
        ResumeBot,
        "send_message",
        lambda self, text, chat_id=None, thread_id=None: {
            "ok": False,
            "description": "boom",
        },
    )
    assert alert.check() == 0
    assert resumes == []
    assert "auth reply failed" in capsys.readouterr().err
    saved = json.loads((tmp_path / "alert.json").read_text(encoding="utf-8"))
    assert saved["auth_offset"] == 10


def test_check_auth_resumed_consumes_update_even_if_reply_fails(
    monkeypatch, tmp_path, capsys
):
    resumes = _auth_env(
        monkeypatch,
        tmp_path,
        updates=[_resume_update()],
        snap_auth="",
    )
    monkeypatch.setattr(
        ResumeBot,
        "send_message",
        lambda self, text, chat_id=None, thread_id=None: {
            "ok": False,
            "description": "boom",
        },
    )
    assert alert.check() == 0
    assert resumes == ["resume"]
    assert "auth reply failed" in capsys.readouterr().err
    saved = json.loads((tmp_path / "alert.json").read_text(encoding="utf-8"))
    assert saved["auth_offset"] == 11


def test_check_auth_get_updates_failure_does_not_break(monkeypatch, tmp_path, capsys):
    _auth_env(monkeypatch, tmp_path, updates=[], snap_auth="")
    monkeypatch.setattr(
        ResumeBot,
        "get_updates",
        lambda self, offset=None, limit=100, timeout=0: {
            "ok": False,
            "description": "boom",
        },
    )
    state_path = tmp_path / "alert.json"
    state_path.write_text(json.dumps({"auth_offset": 5}), encoding="utf-8")
    assert alert.check() == 0
    assert "auth getUpdates failed" in capsys.readouterr().err
    assert json.loads(state_path.read_text(encoding="utf-8"))["auth_offset"] == 5


def test_check_auth_lock_busy_preserves_update(monkeypatch, tmp_path):
    resumes = _auth_env(
        monkeypatch,
        tmp_path,
        updates=[_resume_update()],
        snap_auth="",
    )
    calls = []
    monkeypatch.setattr(
        alert.auth, "check_session", lambda: calls.append(1) or (True, "")
    )
    lock = FileLock(paths.TDL_AUTH_LOCK)
    assert lock.acquire()
    try:
        assert alert.check() == 0
    finally:
        lock.release()
    assert calls == []
    assert resumes == []
    assert ResumeBot.sent == []
    saved = json.loads((tmp_path / "alert.json").read_text(encoding="utf-8"))
    assert saved["auth_offset"] == 10
