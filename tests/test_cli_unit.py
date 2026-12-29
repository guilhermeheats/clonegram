import gzip
import json
import os
import time
from types import SimpleNamespace

from clonegram import __version__, cli, progress, state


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
    assert "RUNNING" in out
    assert "50.00%" in out

    monkeypatch.setattr(
        cli, "collect_status", lambda: status(running=False, paused=False)
    )
    assert cli.cmd_status(args(json=False)) == 1
    assert "STOPPED" in capsys.readouterr().out

    monkeypatch.setattr(cli, "collect_status", lambda: status(paused=True))
    cli.cmd_status(args(json=False))
    assert "PAUSED" in capsys.readouterr().out


def test_cmd_status_prints_worker_state(monkeypatch, capsys):
    monkeypatch.setattr(
        cli,
        "collect_status",
        lambda: status(running=False, worker_state="complete"),
    )
    assert cli.cmd_status(args(json=False)) == 1
    out = capsys.readouterr().out
    assert "complete (manifest finished)" in out

    monkeypatch.setattr(
        cli,
        "collect_status",
        lambda: status(running=False, worker_state="failed_exhausted"),
    )
    assert cli.cmd_status(args(json=False)) == 1
    out = capsys.readouterr().out
    assert "blocked (attempts exhausted)" in out


def test_cmd_status_shows_block_progress(monkeypatch, capsys):
    monkeypatch.setattr(
        cli,
        "collect_status",
        lambda: status(
            sid=11697,
            part=21,
            block_percent=80.0,
            block_overall_percent=21.4,
            block_current_item=2,
            block_items_total=7,
            block_eta="3m48s",
            block_speed="572.90 KB/s",
        ),
    )
    assert cli.cmd_status(args(json=False)) == 0
    out = capsys.readouterr().out
    assert "block:" in out
    assert "21.4%" in out
    assert "item 2/7" in out
    assert "~3m48s" in out
    assert "572.90 KB/s" in out

    monkeypatch.setattr(
        cli,
        "collect_status",
        lambda: status(
            sid=11697,
            part=21,
            block_percent=80.0,
            block_eta="3m48s",
            block_speed="572.90 KB/s",
        ),
    )
    assert cli.cmd_status(args(json=False)) == 0
    assert "80.0%" in capsys.readouterr().out


def test_collect_status_reads_block_progress(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "_STATUS_CACHE", {})
    progress.clear_cache()
    log_dir = tmp_path / "forward-logs"
    log_dir.mkdir()
    (log_dir / "11697-21.log").write_text(
        "80.0% [######..] [480.16 MB in 14m18s; ~ETA: 3m48s; 572.90 KB/s]\n",
        encoding="utf-8",
    )
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(
        json.dumps([{"sid": 11697, "part": 21, "name": "021.json", "count": 7}]),
        encoding="utf-8",
    )
    monkeypatch.setattr(cli.paths, "LOG_DIR", str(log_dir))
    monkeypatch.setattr(cli.paths, "STATE", str(tmp_path / "state.json"))
    monkeypatch.setattr(cli.paths, "MANIFEST", str(manifest_path))
    monkeypatch.setattr(cli.paths, "WORKER_STATE", str(tmp_path / "worker.json"))
    monkeypatch.setattr(cli.paths, "PAUSE", str(tmp_path / "pause"))
    monkeypatch.setattr(cli.paths, "PAUSED", str(tmp_path / "paused"))
    monkeypatch.setattr(cli, "load_state", lambda _path: {})
    monkeypatch.setattr(cli, "_tdl_info", lambda: (11697, 21, "ram"))
    monkeypatch.setattr(cli, "_systemd_active", lambda: True)
    monkeypatch.setattr(cli, "_tmux_active", lambda: False)
    monkeypatch.setattr(cli, "_pid", lambda: None)
    monkeypatch.setattr(cli, "_latest_log", lambda: None)
    monkeypatch.setattr(cli.service, "is_enabled_cached", lambda: "enabled")
    monkeypatch.setattr(cli.service, "linger_enabled_cached", lambda: True)
    data = cli.collect_status()
    assert data["block_percent"] == 80.0
    assert data["block_overall_percent"] == 11.4
    assert data["block_items_done"] == 0
    assert data["block_items_total"] == 7
    assert data["block_current_item"] == 1
    assert data["block_eta"] == "3m48s"
    assert data["block_speed"] == "572.90 KB/s"
    assert data["block_bytes"] == "480.16 MB"
    assert data["block_elapsed"] == "14m18s"

    monkeypatch.setattr(cli, "_tdl_info", lambda: (None, None, None))
    data = cli.collect_status()
    assert data["block_percent"] is None
    assert data["block_overall_percent"] is None
    assert data["block_eta"] == ""

    monkeypatch.setattr(cli, "_tdl_info", lambda: (11697, 21, "ram"))
    manifest_path.write_text(
        json.dumps([{"sid": 11697, "part": 21, "name": "other.json", "count": 7}]),
        encoding="utf-8",
    )
    data = cli.collect_status()
    assert data["block_items_total"] == 7
    assert data["block_overall_percent"] == 11.4


def test_cmd_pause_wait(monkeypatch, capsys):
    called = []
    monkeypatch.setattr(cli.service, "request_pause", lambda: called.append(1))
    assert cli.cmd_pause(args(wait=False)) == 0
    assert called == [1]
    monkeypatch.setattr(cli.service, "pause_and_wait", lambda: True)
    assert cli.cmd_pause(args(wait=True)) == 0
    assert "worker paused" in capsys.readouterr().out
    monkeypatch.setattr(cli.service, "pause_and_wait", lambda: False)
    assert cli.cmd_pause(args(wait=True)) == 0
    assert "worker is not running" in capsys.readouterr().out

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


def test_cmd_login_and_parser(monkeypatch):
    calls = []
    monkeypatch.setattr(
        cli.auth,
        "login",
        lambda login_type=None, force=False: calls.append((login_type, force)) or 0,
    )
    assert cli.cmd_login(args(type="qr", force=True)) == 0
    assert calls == [("qr", True)]
    calls.clear()
    monkeypatch.setattr(cli.config, "load_env_file", lambda: None)
    assert cli.main(["login", "--type", "code", "--force"]) == 0
    assert calls == [("code", True)]
    assert cli.main(["login"]) == 0
    assert calls[-1] == (None, False)


def test_with_pause_handles_timeout_and_keyboard_interrupt(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.setattr(cli.paths, "PAUSE", str(tmp_path / "pause"))
    monkeypatch.setattr(cli.paths, "PAUSED", str(tmp_path / "paused"))
    calls = []
    monkeypatch.setattr(cli.service, "resume", lambda: calls.append("resume"))

    def timeout():
        raise TimeoutError("timeout waiting for pause")

    monkeypatch.setattr(cli.service, "pause_and_wait", timeout)
    assert cli._with_pause(lambda: 1) == 1
    assert calls == ["resume"]
    err = capsys.readouterr().err
    assert "error:" in err
    assert "timeout waiting for pause" in err

    monkeypatch.setattr(cli.service, "pause_and_wait", lambda: True)

    def interrupted():
        raise KeyboardInterrupt

    assert cli._with_pause(interrupted) == 130
    assert calls == ["resume", "resume"]
    assert "canceled" in capsys.readouterr().err

    # Interrupt while waiting (paused still False) clears the pending pause.
    monkeypatch.setattr(
        cli.service,
        "pause_and_wait",
        lambda: (_ for _ in ()).throw(KeyboardInterrupt()),
    )
    assert cli._with_pause(lambda: 1) == 130
    assert calls == ["resume", "resume", "resume"]
    capsys.readouterr()

    # Pre-existing manual pause is preserved on timeout/interrupt.
    calls.clear()
    (tmp_path / "pause").write_text("", encoding="utf-8")
    monkeypatch.setattr(cli.service, "pause_and_wait", timeout)
    assert cli._with_pause(lambda: 1) == 1
    assert calls == []
    monkeypatch.setattr(
        cli.service,
        "pause_and_wait",
        lambda: (_ for _ in ()).throw(KeyboardInterrupt()),
    )
    assert cli._with_pause(lambda: 1) == 130
    assert calls == []
    capsys.readouterr()


def test_cmd_reset_timeout_clears_pause(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli.paths, "PAUSE", str(tmp_path / "pause"))
    monkeypatch.setattr(cli.paths, "PAUSED", str(tmp_path / "paused"))
    calls = []
    monkeypatch.setattr(
        cli.service,
        "pause_and_wait",
        lambda: (_ for _ in ()).throw(TimeoutError("timeout reset")),
    )
    monkeypatch.setattr(cli.service, "resume", lambda: calls.append("resume"))
    assert cli.cmd_reset(args(sid=1, yes=True, force=False, no_restart=False)) == 1
    assert calls == ["resume"]
    assert "timeout reset" in capsys.readouterr().err

    calls.clear()
    assert cli.cmd_reset(args(sid=1, yes=True, force=False, no_restart=True)) == 1
    assert calls == []
    capsys.readouterr()

    (tmp_path / "pause").write_text("", encoding="utf-8")
    assert cli.cmd_reset(args(sid=1, yes=True, force=False, no_restart=False)) == 1
    assert calls == []
    assert "timeout reset" in capsys.readouterr().err

    calls.clear()
    monkeypatch.setattr(
        cli.service,
        "pause_and_wait",
        lambda: (_ for _ in ()).throw(KeyboardInterrupt()),
    )
    assert cli.cmd_reset(args(sid=1, yes=True, force=False, no_restart=False)) == 130
    assert calls == []
    assert "canceled" in capsys.readouterr().err

    (tmp_path / "pause").unlink()
    calls.clear()
    monkeypatch.setattr(cli.service, "resume", lambda: calls.append("resume"))
    assert cli.cmd_reset(args(sid=1, yes=True, force=False, no_restart=False)) == 130
    assert calls == ["resume"]
    calls.clear()
    assert cli.cmd_reset(args(sid=1, yes=True, force=False, no_restart=True)) == 130
    assert calls == []
    capsys.readouterr()


def test_collect_status_error_and_status_command(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "_STATUS_CACHE", {})
    state_path = tmp_path / "state.json"
    state_path.write_text("{invalid", encoding="utf-8")
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text("[]", encoding="utf-8")
    monkeypatch.setattr(cli.paths, "STATE", str(state_path))
    monkeypatch.setattr(cli.paths, "MANIFEST", str(manifest_path))
    monkeypatch.setattr(cli.paths, "WORKER_STATE", str(tmp_path / "worker.json"))
    monkeypatch.setattr(cli.paths, "PAUSE", str(tmp_path / "pause"))
    monkeypatch.setattr(cli.paths, "PAUSED", str(tmp_path / "paused"))
    monkeypatch.setattr(cli, "_systemd_active", lambda: True)
    monkeypatch.setattr(cli, "_tmux_active", lambda: False)
    monkeypatch.setattr(cli, "_pid", lambda: None)
    monkeypatch.setattr(cli, "_tdl_info", lambda: (None, None, None))
    monkeypatch.setattr(cli, "_latest_log", lambda: None)
    monkeypatch.setattr(cli.service, "is_enabled_cached", lambda: "enabled")
    monkeypatch.setattr(cli.service, "linger_enabled_cached", lambda: True)

    data = cli.collect_status()
    assert "invalid JSON" in data["error"]
    assert data["done_parts"] == 0

    assert cli.cmd_status(args(json=False)) == 1
    assert "invalid JSON" in capsys.readouterr().err
    assert cli.cmd_status(args(json=True)) == 1
    assert "error" in json.loads(capsys.readouterr().out)


def test_collect_status_rejects_invalid_shapes(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "_STATUS_CACHE", {})
    state_path = tmp_path / "state.json"
    manifest_path = tmp_path / "manifest.json"
    monkeypatch.setattr(cli.paths, "STATE", str(state_path))
    monkeypatch.setattr(cli.paths, "MANIFEST", str(manifest_path))
    monkeypatch.setattr(cli.paths, "WORKER_STATE", str(tmp_path / "worker.json"))
    monkeypatch.setattr(cli.paths, "PAUSE", str(tmp_path / "pause"))
    monkeypatch.setattr(cli.paths, "PAUSED", str(tmp_path / "paused"))
    monkeypatch.setattr(cli, "_systemd_active", lambda: True)
    monkeypatch.setattr(cli, "_tmux_active", lambda: False)
    monkeypatch.setattr(cli, "_pid", lambda: None)
    monkeypatch.setattr(cli, "_tdl_info", lambda: (None, None, None))
    monkeypatch.setattr(cli, "_latest_log", lambda: None)
    monkeypatch.setattr(cli.service, "is_enabled_cached", lambda: "enabled")
    monkeypatch.setattr(cli.service, "linger_enabled_cached", lambda: True)

    state_path.write_text(json.dumps({"1:001.json": 1}), encoding="utf-8")
    manifest_path.write_text("[]", encoding="utf-8")
    data = cli.collect_status()
    assert "records must be objects" in data["error"]

    state_path.write_text("{}", encoding="utf-8")
    manifest_path.write_text(json.dumps(["x"]), encoding="utf-8")
    data = cli.collect_status()
    assert "sid/name" in data["error"]
    assert data["total_parts"] == 0

    manifest_path.write_text(json.dumps([{"bytes": 1}]), encoding="utf-8")
    assert cli.cmd_status(args(json=False)) == 1
    assert "sid/name" in capsys.readouterr().err

    manifest_path.write_text(json.dumps({"a": 1}), encoding="utf-8")
    data = cli.collect_status()
    assert "expected list" in data["error"]

    state_path.write_text(
        json.dumps({"1:001.json": {"status": "done", "seconds": "10"}}),
        encoding="utf-8",
    )
    manifest_path.write_text("[]", encoding="utf-8")
    data = cli.collect_status()
    assert "fields with invalid type" in data["error"]

    state_path.write_text(
        json.dumps({"1:001.json": {"status": "done", "bytes": None}}),
        encoding="utf-8",
    )
    data = cli.collect_status()
    assert "fields with invalid type" in data["error"]

    state_path.write_text("{}", encoding="utf-8")
    manifest_path.write_text("{invalid", encoding="utf-8")
    data = cli.collect_status()
    assert "invalid JSON" in data["error"]
    assert data["total_parts"] == 0
    assert cli.cmd_status(args(json=False)) == 1
    err = capsys.readouterr().err
    assert "error:" in err
    assert "invalid JSON" in err


def test_collect_status_caches_state_and_manifest_by_stamp(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "_STATUS_CACHE", {})
    state_path = tmp_path / "state.json"
    manifest_path = tmp_path / "manifest.json"
    state_path.write_text("{}", encoding="utf-8")
    manifest_path.write_text(
        json.dumps([{"sid": 1, "name": "001.json", "bytes": 10}]),
        encoding="utf-8",
    )
    monkeypatch.setattr(cli.paths, "STATE", str(state_path))
    monkeypatch.setattr(cli.paths, "MANIFEST", str(manifest_path))
    monkeypatch.setattr(cli.paths, "WORKER_STATE", str(tmp_path / "worker.json"))
    monkeypatch.setattr(cli.paths, "PAUSE", str(tmp_path / "pause"))
    monkeypatch.setattr(cli.paths, "PAUSED", str(tmp_path / "paused"))
    monkeypatch.setattr(cli, "_systemd_active", lambda: True)
    monkeypatch.setattr(cli, "_tmux_active", lambda: False)
    monkeypatch.setattr(cli, "_pid", lambda: None)
    monkeypatch.setattr(cli, "_tdl_info", lambda: (None, None, None))
    monkeypatch.setattr(cli, "_latest_log", lambda: None)
    monkeypatch.setattr(cli.service, "is_enabled_cached", lambda: "enabled")
    monkeypatch.setattr(cli.service, "linger_enabled_cached", lambda: True)

    reads = {"state": 0, "manifest": 0}
    real_state_loader = cli.load_state
    real_manifest_loader = cli._load_manifest

    def load_state(path):
        reads["state"] += 1
        return real_state_loader(path)

    def load_manifest(path):
        reads["manifest"] += 1
        return real_manifest_loader(path)

    monkeypatch.setattr(cli, "load_state", load_state)
    monkeypatch.setattr(cli, "_load_manifest", load_manifest)

    assert cli.collect_status()["done_parts"] == 0
    assert cli.collect_status()["done_parts"] == 0
    assert reads == {"state": 1, "manifest": 1}

    state_path.write_text(
        json.dumps({"1:001.json": {"status": "done", "bytes": 10}}),
        encoding="utf-8",
    )
    manifest_path.write_text(
        json.dumps(
            [
                {"sid": 1, "name": "001.json", "bytes": 10},
                {"sid": 1, "name": "002.json", "bytes": 20},
            ]
        ),
        encoding="utf-8",
    )
    status_data = cli.collect_status()
    assert status_data["done_parts"] == 1
    assert status_data["version"] == __version__
    assert reads == {"state": 2, "manifest": 2}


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


def test_cmd_logs_missing(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(cli.paths, "LOG", str(tmp_path / "definitely-missing-log"))
    monkeypatch.setattr(cli.paths, "LOG_DIR", str(tmp_path / "missing-logs"))
    assert cli.cmd_logs(args(n=5, follow=False)) == 1
    assert "missing" in capsys.readouterr().err


def test_cmd_logs_strips_ansi_and_preserves_file(monkeypatch, capsys, tmp_path):
    log = tmp_path / "forward-run.log"
    raw = "\x1b[31mERROR boom\x1b[0m\rINFO ready\nsecond line\n"
    log.write_text(raw, encoding="utf-8")
    monkeypatch.setattr(cli.paths, "LOG", str(log))
    monkeypatch.setattr(cli.paths, "LOG_DIR", str(tmp_path / "logs"))
    assert cli.cmd_logs(args(n=10, follow=False)) == 0
    out = capsys.readouterr().out
    assert "ERROR boom" in out
    assert "INFO ready" in out
    assert "\x1b" not in out
    assert log.read_bytes().decode("utf-8") == raw


def test_cmd_logs_filters_and_last(monkeypatch, capsys, tmp_path):
    log = tmp_path / "forward-run.log"
    log.write_text(
        "INFO ready\nERROR failed\nWARN SKIP retry\nerror again\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(cli.paths, "LOG", str(log))
    monkeypatch.setattr(cli.paths, "LOG_DIR", str(tmp_path / "logs"))

    assert cli.cmd_logs(args(n=10, follow=False, grep="error")) == 0
    out = capsys.readouterr().out
    assert "ERROR failed" in out
    assert "error again" in out
    assert "INFO ready" not in out

    assert cli.cmd_logs(args(n=10, follow=False, errors=True)) == 0
    out = capsys.readouterr().out
    assert "ERROR failed" in out
    assert "error again" in out
    assert "WARN SKIP" not in out

    assert cli.cmd_logs(args(n=10, follow=False, level="warn")) == 0
    out = capsys.readouterr().out
    assert "ERROR failed" in out
    assert "WARN SKIP retry" in out
    assert "INFO ready" not in out

    assert cli.cmd_logs(args(n=10, follow=False, last=2)) == 0
    out = capsys.readouterr().out
    assert "WARN SKIP retry" in out
    assert "error again" in out
    assert "ERROR failed" not in out

    assert cli.cmd_logs(args(n=10, follow=False, last=1, grep="error")) == 0
    out = capsys.readouterr().out
    assert "error again" in out
    assert "ERROR failed" not in out

    assert cli.cmd_logs(args(n=10, follow=False, last=0)) == 2
    assert capsys.readouterr().err

    assert cli.cmd_logs(args(n=10, follow=False, errors=True, level="info")) == 2
    assert capsys.readouterr().err
    assert cli.cmd_logs(args(n=10, follow=False, errors=True, level="error")) == 0
    assert "ERROR failed" in capsys.readouterr().out


def test_tail_line_strips_ansi_and_cr(tmp_path):
    log = tmp_path / "run.log"
    log.write_text(
        "old\n\x1b[31mERROR overflow\x1b[0m\rlast \x1b[32mline\x1b[0m\n",
        encoding="utf-8",
    )
    assert cli._tail_line(str(log)) == "last line"


def test_cmd_logs_reads_gzip_fallback_and_tail(tmp_path, monkeypatch, capsys):
    logs = tmp_path / "forward-logs"
    logs.mkdir()
    compressed = logs / "1-1.log.gz"
    with gzip.open(compressed, "wb") as handle:
        handle.write(b"INFO ready\nERROR boom\n")
    monkeypatch.setattr(cli.paths, "LOG", str(tmp_path / "missing.log"))
    monkeypatch.setattr(cli.paths, "LOG_DIR", str(logs))
    assert cli.cmd_logs(args(n=10, follow=False)) == 0
    out = capsys.readouterr().out
    assert "ERROR boom" in out
    assert cli._tail_line(str(compressed)) == "ERROR boom"
    assert cli.cmd_logs(args(n=10, follow=True)) == 1
    assert "compressed" in capsys.readouterr().err


def test_cmd_logs_follow_emits_new_filtered_lines(monkeypatch, capsys, tmp_path):
    log = tmp_path / "forward-run.log"
    log.write_text("ERROR old\n", encoding="utf-8")
    monkeypatch.setattr(cli.paths, "LOG", str(log))
    monkeypatch.setattr(cli.paths, "LOG_DIR", str(tmp_path / "logs"))
    closed = []

    class FakeFollower:
        def __init__(self, path):
            self.path = path
            self.offset = os.path.getsize(path)

        def poll(self):
            return ["INFO skip", "ERROR new"]

        def close(self):
            closed.append(self.path)

    def stop_sleep(_seconds):
        raise KeyboardInterrupt

    monkeypatch.setattr(cli.logview, "LogFollower", FakeFollower)
    monkeypatch.setattr(cli.time, "sleep", stop_sleep)
    assert cli.cmd_logs(args(n=10, follow=True, errors=True)) == 0
    out = capsys.readouterr().out
    assert "ERROR old" in out
    assert "ERROR new" in out
    assert "INFO skip" not in out
    assert closed == [str(log)]


def test_cmd_logs_follow_opens_follower_before_initial_read(
    monkeypatch, capsys, tmp_path
):
    log = tmp_path / "forward-run.log"
    log.write_text("ERROR old\n", encoding="utf-8")
    monkeypatch.setattr(cli.paths, "LOG", str(log))
    monkeypatch.setattr(cli.paths, "LOG_DIR", str(tmp_path / "logs"))
    events = []
    real_follower = cli.logview.LogFollower
    real_read = cli.logview.read_lines

    class SpyFollower(real_follower):
        def __init__(self, path):
            events.append("follower")
            super().__init__(path)

    def racing_read(path, **kwargs):
        events.append(("read", kwargs.get("max_bytes")))
        with open(path, "a", encoding="utf-8") as handle:
            handle.write("ERROR raced\n")
        return real_read(path, **kwargs)

    def stop_sleep(_seconds):
        raise KeyboardInterrupt

    monkeypatch.setattr(cli.logview, "LogFollower", SpyFollower)
    monkeypatch.setattr(cli.logview, "read_lines", racing_read)
    monkeypatch.setattr(cli.time, "sleep", stop_sleep)
    assert cli.cmd_logs(args(n=10, follow=True, errors=True)) == 0
    out = capsys.readouterr().out
    assert events[0] == "follower"
    assert events[1] == ("read", len("ERROR old\n"))
    assert "ERROR old" in out
    assert out.count("ERROR raced") == 1


def test_cmd_worker(monkeypatch):
    calls = []
    monkeypatch.setattr(cli.worker, "run", lambda argv: calls.append(argv) or 0)
    assert cli.cmd_worker(args(once=True, dry_run=True)) == 0
    assert calls == [["--once", "--dry-run"]]


def test_cli_pid_delegates_to_service(monkeypatch):
    calls = []
    monkeypatch.setattr(cli.service, "pid", lambda: calls.append(1) or 42)
    assert cli._pid() == 42
    assert calls == [1]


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
        lambda *a, **k: calls.append(("i", a, k)) or 0,
    )
    monkeypatch.setattr(cli, "_with_pause", lambda fn: fn())
    monkeypatch.setattr(
        cli.bootstrap,
        "run",
        lambda *a, **k: calls.append(("b", a, k)) or 0,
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
    assert calls[0][1] == (True, False, True, "u", "disk")
    assert calls[0][2] == {"alerts": True}
    assert calls[1][0] == "b"
    assert calls[1][1] == (True, True, True, 1, 2)
    assert calls[1][2] == {
        "size": None,
        "yes": False,
        "content_aware": False,
    }
    assert calls[2][0] == "d"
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
        return {"ok": True, "result": {"is_forum": True, "title": "Destination"}}

    def get_member(self, _user_id):
        return {"ok": True, "result": {"status": "creator"}}


def test_cmd_doctor_reports_invalid_json(tmp_path, monkeypatch, capsys):
    env_file = tmp_path / "env"
    token_file = tmp_path / "token"
    env_file.write_text("CLONEGRAM_CHAT_ID=-1001\n", encoding="utf-8")
    token_file.write_text("token", encoding="utf-8")
    os.chmod(env_file, 0o600)
    os.chmod(token_file, 0o600)
    for name in ("manifest", "topics", "state", "sigs"):
        (tmp_path / name).write_text("invalid", encoding="utf-8")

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
    monkeypatch.setenv("CLONEGRAM_BOT_TOKEN_FILE", str(token_file))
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
    assert "invalid" in out
    assert "result: 4 failure(s)" in out


def test_cmd_tune_shows_defaults(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("CLONEGRAM_ENV_FILE", str(tmp_path / "env"))
    for name in (
        "CLONEGRAM_TDL_THREADS",
        "CLONEGRAM_TDL_POOL",
        "CLONEGRAM_TDL_DELAY",
        "CLONEGRAM_TDL_LIMIT",
    ):
        monkeypatch.delenv(name, raising=False)
    assert cli.cmd_tune(args(json=False)) == 0
    out = capsys.readouterr().out
    assert "config: 16/16/200ms/2" in out
    assert "CLONEGRAM_TDL_THREADS" in out


def test_cmd_tune_json_origins(monkeypatch, capsys, tmp_path):
    env = tmp_path / "env"
    env.write_text("CLONEGRAM_TDL_THREADS=8\n", encoding="utf-8")
    monkeypatch.setenv("CLONEGRAM_ENV_FILE", str(env))
    for name in (
        "CLONEGRAM_TDL_THREADS",
        "CLONEGRAM_TDL_POOL",
        "CLONEGRAM_TDL_DELAY",
        "CLONEGRAM_TDL_LIMIT",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("CLONEGRAM_TDL_POOL", "32")
    assert cli.cmd_tune(args(json=True)) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["origins"] == {
        "threads": "file",
        "pool": "environment",
        "delay": "default",
        "limit": "default",
    }


def test_cmd_tune_writes_values(monkeypatch, capsys, tmp_path):
    env = tmp_path / "env"
    env.write_text("CLONEGRAM_SOURCE_ID=1\n", encoding="utf-8")
    monkeypatch.setenv("CLONEGRAM_ENV_FILE", str(env))
    monkeypatch.delenv("CLONEGRAM_TDL_THREADS", raising=False)
    assert cli.cmd_tune(args(json=False, threads=8)) == 0
    text = env.read_text(encoding="utf-8")
    assert "CLONEGRAM_TDL_THREADS=8" in text
    assert "CLONEGRAM_SOURCE_ID=1" in text
    assert "apply with" in capsys.readouterr().out


def test_cmd_tune_invalid_returns_error(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("CLONEGRAM_ENV_FILE", str(tmp_path / "env"))
    assert cli.cmd_tune(args(threads=99, json=False)) == 1
    assert "out of range" in capsys.readouterr().err


def test_cmd_tune_restart(monkeypatch, tmp_path):
    monkeypatch.setenv("CLONEGRAM_ENV_FILE", str(tmp_path / "env"))
    calls = []
    monkeypatch.setattr(
        cli.service, "request_restart", lambda: calls.append(True) or True
    )
    assert cli.cmd_tune(args(threads=8, restart=True, json=False)) == 0
    assert calls == [True]


def test_cmd_tune_reset(monkeypatch, tmp_path):
    env = tmp_path / "env"
    env.write_text("CLONEGRAM_TDL_THREADS=8\nCLONEGRAM_SOURCE_ID=1\n", encoding="utf-8")
    monkeypatch.setenv("CLONEGRAM_ENV_FILE", str(env))
    assert cli.cmd_tune(args(reset=True, restart=False, json=False)) == 0
    text = env.read_text(encoding="utf-8")
    assert "CLONEGRAM_TDL_" not in text
    assert "CLONEGRAM_SOURCE_ID=1" in text


def _bench_state():
    return {
        "1:001.json": {
            "status": "done",
            "seconds": 10,
            "bytes": 10 * 1024**2,
            "ts": 5,
            "tune": "16/16/200ms/2",
            "sid": 1,
            "part": 1,
        },
        "2:001.json": {
            "status": "done",
            "seconds": 20,
            "bytes": 10 * 1024**2,
            "ts": 4,
        },
        "3:001.json": {"status": "failed", "seconds": 1, "bytes": 1, "ts": 6},
    }


def test_cmd_bench_groups(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("CLONEGRAM_ENV_FILE", str(tmp_path / "env"))
    manifest = [{"sid": 1, "name": "001.json", "bytes": 50 * 1024**2}]
    monkeypatch.setattr(cli, "load_state", lambda _path: _bench_state())
    monkeypatch.setattr(cli, "_json", lambda _path, default: manifest)
    assert cli.cmd_bench(args(last=0, json=False)) == 0
    out = capsys.readouterr().out
    assert "16/16/200ms/2" in out
    assert "legacy" in out
    assert "+100%" in out


def test_cmd_bench_json_last(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("CLONEGRAM_ENV_FILE", str(tmp_path / "env"))
    monkeypatch.setattr(cli, "load_state", lambda _path: _bench_state())
    monkeypatch.setattr(cli, "_json", lambda _path, default: [])
    assert cli.cmd_bench(args(last=1, json=True)) == 0
    data = json.loads(capsys.readouterr().out)
    assert len(data) == 1
    assert data[0]["config"] == "16/16/200ms/2"


def test_cmd_status_shows_pending_tune(monkeypatch, capsys):
    monkeypatch.setattr(
        cli,
        "collect_status",
        lambda: status(
            tune="16/16/200ms/2",
            tune_running="2/4/200ms/2",
            tune_block="sid=1 part=2",
        ),
    )
    monkeypatch.setattr(cli.tuning, "file_values", lambda: {})
    assert cli.cmd_status(args(json=False)) == 0
    out = capsys.readouterr().out
    assert "config 16/16/200ms/2" in out
    assert "pending restart" in out


def test_cmd_bootstrap_dry_run_does_not_pause(monkeypatch):
    calls = []

    def no_pause(_fn):
        raise AssertionError("dry-run must not pause the worker")

    monkeypatch.setattr(cli, "_with_pause", no_pause)
    monkeypatch.setattr(cli.bootstrap, "dry_run", lambda **k: calls.append(k) or 0)
    result = cli.cmd_bootstrap(
        args(
            force=False,
            skip_export=False,
            split=None,
            block_gb=None,
            block_mb=None,
            size="2GiB",
            dry_run=True,
            json=False,
            yes=False,
        )
    )
    assert result == 0
    assert calls == [
        {
            "size": "2GiB",
            "split": None,
            "block_gb": None,
            "block_mb": None,
            "as_json": False,
            "content_aware": False,
        }
    ]


def test_cmd_bootstrap_rejects_size_and_legacy(capsys):
    result = cli.cmd_bootstrap(
        args(
            force=False,
            skip_export=False,
            split=None,
            block_gb=1,
            block_mb=0,
            size="2GiB",
            dry_run=False,
            json=False,
            yes=False,
        )
    )
    assert result == 2
    assert "not both" in capsys.readouterr().err


def test_cmd_service_status(monkeypatch, capsys):
    monkeypatch.setattr(
        cli.service,
        "service_state",
        lambda: {
            "unit": "clonegram.service",
            "installed": True,
            "active": True,
            "enabled": "enabled",
            "linger": True,
        },
    )
    assert cli.cmd_service(args(action="status", now=False)) == 0
    out = capsys.readouterr().out
    assert "active:    yes" in out
    assert "boot:     enabled" in out
    assert "linger:   yes" in out


def test_cmd_service_not_installed(monkeypatch, capsys):
    monkeypatch.setattr(
        cli.service,
        "service_state",
        lambda: {
            "unit": "u",
            "installed": False,
            "active": False,
            "enabled": "unknown",
            "linger": None,
        },
    )
    assert cli.cmd_service(args(action="status", now=False)) == 1
    assert "installed: no" in capsys.readouterr().out


def test_cmd_service_now_only_for_actions(capsys):
    assert cli.cmd_service(args(action="status", now=True)) == 2
    assert "--now" in capsys.readouterr().err


def test_cmd_service_on_off(monkeypatch):
    calls = []
    monkeypatch.setattr(
        cli.service, "enable", lambda now: calls.append(("on", now)) or 0
    )
    monkeypatch.setattr(
        cli.service, "disable", lambda now: calls.append(("off", now)) or 0
    )
    assert cli.cmd_service(args(action="on", now=True)) == 0
    assert cli.cmd_service(args(action="off", now=False)) == 0
    assert calls == [("on", True), ("off", False)]


def test_cmd_status_metrics_and_boot(monkeypatch, capsys):
    monkeypatch.setattr(
        cli,
        "collect_status",
        lambda: status(rate_mbps=2.5, eta_hours=19.0, boot="enabled"),
    )
    assert cli.cmd_status(args(json=False)) == 0
    out = capsys.readouterr().out
    assert "rate:     2.50 MB/s | ETA 19h" in out
    assert "boot:     enabled" in out


def test_collect_status_rate_and_eta(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "_STATUS_CACHE", {})
    manifest_path = tmp_path / "manifest.json"
    manifest = [
        {"sid": 1, "name": "001.json", "bytes": 2 << 20},
        {"sid": 1, "name": "002.json", "bytes": 2 << 20},
        {"sid": 1, "name": "003.json", "bytes": 1024 << 20},
    ]
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    monkeypatch.setattr(cli.paths, "STATE", str(tmp_path / "state.json"))
    monkeypatch.setattr(cli.paths, "MANIFEST", str(manifest_path))
    monkeypatch.setattr(cli.paths, "WORKER_STATE", str(tmp_path / "worker.json"))
    monkeypatch.setattr(cli.paths, "PAUSE", str(tmp_path / "pause"))
    monkeypatch.setattr(cli.paths, "PAUSED", str(tmp_path / "paused"))
    state = {
        "1:001.json": {"status": "done", "bytes": 2 << 20, "seconds": 10, "ts": 2},
        "1:002.json": {"status": "done", "bytes": 2 << 20, "seconds": 10, "ts": 1},
    }
    monkeypatch.setattr(cli, "load_state", lambda _path: state)
    monkeypatch.setattr(cli, "_systemd_active", lambda: True)
    monkeypatch.setattr(cli, "_tmux_active", lambda: False)
    monkeypatch.setattr(cli, "_pid", lambda: None)
    monkeypatch.setattr(cli, "_tdl_info", lambda: (None, None, None))
    monkeypatch.setattr(cli, "_latest_log", lambda: None)
    monkeypatch.setattr(cli.service, "is_enabled_cached", lambda: "enabled")
    monkeypatch.setattr(cli.service, "linger_enabled_cached", lambda: True)
    status_data = cli.collect_status()
    assert status_data["rate_mbps"] == 0.2
    assert status_data["eta_hours"] > 0
    assert status_data["boot"] == "enabled"
    assert status_data["linger"] is True


def test_collect_status_validates_worker_state(tmp_path, monkeypatch):
    manifest = tmp_path / "parts2-manifest.json"
    manifest.write_text("[]", encoding="utf-8")
    worker_state = tmp_path / "worker-state.json"
    monkeypatch.setattr(cli.paths, "MANIFEST", str(manifest))
    monkeypatch.setattr(cli.paths, "WORKER_STATE", str(worker_state))
    monkeypatch.setattr(cli, "load_state", lambda _path: {})
    monkeypatch.setattr(cli, "_systemd_active", lambda: True)
    monkeypatch.setattr(cli, "_tmux_active", lambda: False)
    monkeypatch.setattr(cli, "_pid", lambda: None)
    monkeypatch.setattr(cli, "_tdl_info", lambda: (None, None, None))
    monkeypatch.setattr(cli, "_latest_log", lambda: None)
    monkeypatch.setattr(cli.service, "is_enabled_cached", lambda: "enabled")
    monkeypatch.setattr(cli.service, "linger_enabled_cached", lambda: True)
    worker_state.write_text(
        json.dumps({"state": "complete", "manifest": [1, 2, 3]}),
        encoding="utf-8",
    )
    assert cli.collect_status()["worker_state"] == ""
    worker_state.write_text(
        json.dumps({"state": "complete", "manifest": list(state.stamp(manifest))}),
        encoding="utf-8",
    )
    assert cli.collect_status()["worker_state"] == "complete"


def test_collect_status_ignores_stale_done(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "_STATUS_CACHE", {})
    monkeypatch.setattr(cli.paths, "STATE", str(tmp_path / "state.json"))
    monkeypatch.setattr(cli.paths, "PAUSE", str(tmp_path / "pause"))
    monkeypatch.setattr(cli.paths, "PAUSED", str(tmp_path / "paused"))
    manifest = tmp_path / "parts2-manifest.json"
    manifest.write_text(
        json.dumps(
            [
                {
                    "sid": 1,
                    "part": 1,
                    "name": "001.json",
                    "count": 1,
                    "bytes": 100,
                    "sha256": "new",
                }
            ]
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(cli.paths, "MANIFEST", str(manifest))
    monkeypatch.setattr(cli.paths, "WORKER_STATE", str(tmp_path / "missing"))
    monkeypatch.setattr(cli, "_systemd_active", lambda: True)
    monkeypatch.setattr(cli, "_tmux_active", lambda: False)
    monkeypatch.setattr(cli, "_pid", lambda: None)
    monkeypatch.setattr(cli, "_tdl_info", lambda: (None, None, None))
    monkeypatch.setattr(cli, "_latest_log", lambda: None)
    monkeypatch.setattr(cli.service, "is_enabled_cached", lambda: "enabled")
    monkeypatch.setattr(cli.service, "linger_enabled_cached", lambda: True)
    stale = {
        "1:001.json": {
            "status": "done",
            "count": 1,
            "bytes": 100,
            "sha256": "old",
        }
    }
    monkeypatch.setattr(cli, "load_state", lambda _path: stale)
    assert cli.collect_status()["done_parts"] == 0
    stale["1:001.json"]["sha256"] = "new"
    assert cli.collect_status()["done_parts"] == 1


def test_cmd_install_no_alerts(monkeypatch):
    calls = []
    monkeypatch.setattr(cli.install, "run", lambda *a, **k: calls.append((a, k)) or 0)
    assert (
        cli.cmd_install(
            args(
                start=False,
                force=False,
                dry_run=True,
                unit_name="u",
                tmp_mode="auto",
                no_alerts=True,
            )
        )
        == 0
    )
    assert calls[0][1] == {"alerts": False}


def test_cmd_alert_actions(monkeypatch):
    calls = []
    monkeypatch.setattr(
        cli.alert, "check", lambda dry_run=False: calls.append(("check", dry_run)) or 0
    )
    monkeypatch.setattr(cli.alert, "test", lambda: calls.append(("test",)) or 0)
    monkeypatch.setattr(cli.alert, "status", lambda: calls.append(("status",)) or 0)
    monkeypatch.setattr(
        cli.alert, "setup", lambda forum=False: calls.append(("setup", forum)) or 0
    )
    monkeypatch.setattr(cli.alert, "install", lambda: calls.append(("install",)) or 0)
    monkeypatch.setattr(
        cli.alert, "uninstall", lambda: calls.append(("uninstall",)) or 0
    )
    assert cli.cmd_alert_check(args(dry_run=True)) == 0
    assert cli.cmd_alert_test(None) == 0
    assert cli.cmd_alert_status(None) == 0
    assert cli.cmd_alert_setup(args(forum=True)) == 0
    assert cli.cmd_alert_install(None) == 0
    assert cli.cmd_alert_uninstall(None) == 0
    assert calls == [
        ("check", True),
        ("test",),
        ("status",),
        ("setup", True),
        ("install",),
        ("uninstall",),
    ]


def test_cmd_retry_auth(monkeypatch):
    calls = []
    monkeypatch.setattr(
        cli.retry,
        "run",
        lambda yes=False, dry_run=False: calls.append((yes, dry_run)) or 0,
    )
    assert cli.cmd_retry(args(yes=True, dry_run=False)) == 0
    assert cli.cmd_retry(args(yes=False, dry_run=True)) == 0
    assert calls == [(True, False), (False, True)]


def test_cmd_prune_logs(monkeypatch):
    calls = []
    monkeypatch.setattr(
        cli.logs,
        "prune",
        lambda days, yes, dry_run, **kwargs: (
            calls.append((days, yes, dry_run, kwargs)) or 0
        ),
    )
    assert cli.cmd_prune_logs(args(days=7, yes=True, dry_run=False)) == 0
    assert (
        cli.cmd_prune_logs(
            args(
                days=3,
                yes=False,
                dry_run=True,
                compress_after_days=2,
                max_bytes=1024,
            )
        )
        == 0
    )
    assert calls == [
        (7, True, False, {"compress_after_days": None, "max_bytes": None}),
        (3, False, True, {"compress_after_days": 2, "max_bytes": 1024}),
    ]


def test_cmd_prune_logs_dry_run_uses_new_flags(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli.paths, "LOG_DIR", str(tmp_path))
    monkeypatch.setattr(cli.logs, "_active_block_names", lambda: set())
    old = tmp_path / "old.log"
    old.write_text("old\n", encoding="utf-8")
    os.utime(old, (time.time() - 2 * 86400,) * 2)
    fresh = tmp_path / "new.log"
    fresh.write_text("new\n", encoding="utf-8")
    assert (
        cli.cmd_prune_logs(
            args(
                days=3,
                yes=False,
                dry_run=True,
                compress_after_days=1,
                max_bytes=0,
            )
        )
        == 0
    )
    out = capsys.readouterr().out
    assert "would compress:" in out
    assert "old.log" in out
    assert old.exists() and fresh.exists()


def test_cmd_prune_logs_install(monkeypatch):
    calls = []
    monkeypatch.setattr(
        cli.logs, "install_timer", lambda days: calls.append(("install", days)) or 0
    )
    monkeypatch.setattr(
        cli.logs, "uninstall_timer", lambda: calls.append(("uninstall",)) or 0
    )
    assert (
        cli.cmd_prune_logs(
            args(days=7, yes=False, dry_run=False, install=True, uninstall=False)
        )
        == 0
    )
    assert (
        cli.cmd_prune_logs(
            args(days=3, yes=False, dry_run=False, install=False, uninstall=True)
        )
        == 0
    )
    assert (
        cli.cmd_prune_logs(
            args(days=3, yes=False, dry_run=False, install=True, uninstall=True)
        )
        == 2
    )
    assert (
        cli.cmd_prune_logs(
            args(days=3, yes=False, dry_run=True, install=True, uninstall=False)
        )
        == 2
    )
    assert (
        cli.cmd_prune_logs(
            args(days=3, yes=False, dry_run=True, install=False, uninstall=True)
        )
        == 2
    )
    assert calls == [("install", 7), ("uninstall",)]
    assert (
        cli.cmd_prune_logs(
            args(
                days=3,
                yes=False,
                dry_run=False,
                install=True,
                uninstall=False,
                max_bytes=1024,
            )
        )
        == 2
    )
    assert (
        cli.cmd_prune_logs(
            args(
                days=3,
                yes=False,
                dry_run=False,
                install=False,
                uninstall=True,
                compress_after_days=2,
            )
        )
        == 2
    )


def test_cmd_backup_actions(monkeypatch, capsys):
    calls = []
    monkeypatch.setattr(
        cli.backup,
        "setup",
        lambda **k: calls.append(("setup", k)) or 0,
    )
    monkeypatch.setattr(
        cli.backup,
        "run",
        lambda dry_run=False, scheduled=False: (
            calls.append(("run", dry_run, scheduled)) or 0
        ),
    )
    monkeypatch.setattr(cli.backup, "status", lambda: calls.append(("status",)) or 0)
    monkeypatch.setattr(
        cli.backup,
        "list_backups",
        lambda: [
            {
                "name": "clonegram-backup-20260101-000000.tar.gz",
                "path": "x",
                "size": 1024**2,
                "mtime": 1767268800,
                "sha": True,
            }
        ],
    )
    monkeypatch.setattr(
        cli.backup, "set_enabled", lambda value: calls.append(("enabled", value)) or 0
    )
    monkeypatch.setattr(
        cli.backup, "install_timer", lambda: calls.append(("install",)) or 0
    )
    monkeypatch.setattr(
        cli.backup, "uninstall_timer", lambda: calls.append(("uninstall",)) or 0
    )
    assert (
        cli.cmd_backup_setup(
            args(
                dir="/tmp/bk",
                enable=True,
                disable=False,
                keep=3,
                include_raw=False,
                no_include_raw=True,
            )
        )
        == 0
    )
    assert (
        cli.cmd_backup_setup(
            args(dir=None, enable=True, disable=True, keep=None, include_raw=None)
        )
        == 2
    )
    assert (
        cli.cmd_backup_setup(
            args(
                dir=None,
                enable=False,
                disable=False,
                keep=0,
                include_raw=False,
                no_include_raw=False,
            )
        )
        == 2
    )
    assert (
        cli.cmd_backup_setup(
            args(
                dir=None,
                enable=False,
                disable=False,
                keep=None,
                include_raw=True,
                no_include_raw=True,
            )
        )
        == 2
    )
    assert cli.cmd_backup_run(args(dry_run=True, scheduled=False)) == 0
    assert cli.cmd_backup_status(None) == 0
    assert cli.cmd_backup_list(None) == 0
    monkeypatch.setattr(cli.backup, "verify", lambda name=None: 0)
    assert cli.cmd_backup_verify(args(name="x")) == 0
    assert cli.cmd_backup_enable(None) == 0
    assert cli.cmd_backup_disable(None) == 0
    assert cli.cmd_backup_install(None) == 0
    assert cli.cmd_backup_uninstall(None) == 0
    assert (
        "setup",
        {
            "dir": "/tmp/bk",
            "enabled": True,
            "keep": 3,
            "include_raw": False,
        },
    ) in calls
    assert ("run", True, False) in calls
    assert ("enabled", True) in calls
    assert ("enabled", False) in calls
    out = capsys.readouterr().out
    assert "clonegram-backup-20260101-000000.tar.gz" in out


def test_backup_parser_include_raw(monkeypatch):
    calls = []
    monkeypatch.setattr(cli.config, "load_env_file", lambda: None)
    monkeypatch.setattr(cli.backup, "setup", lambda **k: calls.append(k) or 0)
    assert (
        cli.main(["backup", "setup", "--dir", "/tmp/x", "--enable", "--include-raw"])
        == 0
    )
    assert calls == [
        {
            "dir": "/tmp/x",
            "enabled": True,
            "keep": None,
            "include_raw": True,
        }
    ]
