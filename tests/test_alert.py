import json

from clonegram import alert, config, paths, state
from clonegram.telegram.bot import Bot

NOW = 1_000_000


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
        "last_line": "linha",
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
    assert "SEM AUTORIZAÇÃO" in text
    assert "tdl login" in text
    assert "recuperado (down)" in text
    assert "Progresso: 10 partes, 5 falhas" in text


def test_format_message_disk():
    text = alert.format_message(
        snap(disk_free=5 << 30, disk_total=100 << 30, disk_pct=5.0),
        ["disk"],
    )
    assert "pouco espaço em disco" in text
    assert "5.0 GiB de 100.0 GiB" in text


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
    assert "worker PARADO" in text
    assert "tentativas esgotadas" in text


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


def test_auth_error_ignores_old_stdout_when_running(tmp_path, monkeypatch):
    logs = tmp_path / "forward-logs"
    logs.mkdir()
    (logs / "1-1.log").write_text("ok\n", encoding="utf-8")
    run_log = tmp_path / "forward-run.log"
    run_log.write_text(
        "auth perdida: AUTH_KEY_UNREGISTERED; pausando worker\n", encoding="utf-8"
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
    assert "SEM AUTORIZAÇÃO" in capsys.readouterr().out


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
            return {"ok": True, "result": {"username": "meu_bot"}}

    monkeypatch.setattr(alert, "Bot", SetupBot)
    monkeypatch.setenv("CLONEGRAM_ALERT_CHAT_ID", "")
    monkeypatch.setattr(config, "load_env_file", lambda path=None: None)
    assert alert.setup() == 1
    assert "t.me/meu_bot" in capsys.readouterr().err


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
    assert "removido" in capsys.readouterr().out


def test_check_without_chat_does_not_fail(monkeypatch, tmp_path, capsys):
    _fake_env(monkeypatch, chat=0)
    monkeypatch.setattr(paths, "ALERT_STATE", str(tmp_path / "alert.json"))
    monkeypatch.setattr(alert, "snapshot", lambda now=None: snap(auth="not authorized"))
    monkeypatch.setattr(alert, "load_state_file", lambda path=None: {})
    assert alert.check() == 0
    assert "não configurado" in capsys.readouterr().out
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
    assert "outro alert check em execução" in capsys.readouterr().err
    assert alert.check() == 0
    assert FakeBot.sent
    assert state_path.exists()
