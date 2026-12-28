import fcntl
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

from clonegram import paths, state, worker
from clonegram.state import part_matches
from clonegram.worker import (
    _env_float,
    _env_int,
    _env_size,
    build_queue,
    sleep_interruptible,
)

ROOT = Path(__file__).resolve().parents[1]


def setup(tmp_path, body="exit 0"):
    base = tmp_path
    part_dir = base / "parts2" / "100"
    part_dir.mkdir(parents=True)
    part_path = part_dir / "001.json"
    part_path.write_text(
        json.dumps({"id": 1, "messages": [{"id": 5, "type": "message"}]}),
        encoding="utf-8",
    )
    (base / "parts2-manifest.json").write_text(
        json.dumps(
            [
                {
                    "sid": 100,
                    "part": 1,
                    "name": "001.json",
                    "path": str(part_path),
                    "count": 1,
                    "bytes": 10,
                    "max_bytes": 10,
                    "title": "T",
                }
            ]
        ),
        encoding="utf-8",
    )
    (base / "dest-topics.json").write_text(
        json.dumps(
            {"100": {"source_topic": 100, "title": "T", "thread_id": 7, "count": 1}}
        ),
        encoding="utf-8",
    )
    (base / "forward-state.json").write_text("{}", encoding="utf-8")

    bin_dir = base / "bin"
    bin_dir.mkdir()
    tdl = bin_dir / "tdl"
    tdl.write_text(
        f'#!/bin/sh\necho "$@" >> "$CLONEGRAM_TEST_MARKER"\n{body}\n',
        encoding="utf-8",
    )
    tdl.chmod(0o755)

    marker = base / "calls.txt"
    env = os.environ.copy()
    env.update(
        {
            "CLONEGRAM_DIR": str(base),
            "CLONEGRAM_ENV_FILE": str(base / "env"),
            "CLONEGRAM_DEST_ID": "999",
            "CLONEGRAM_TMP_DISK": str(base / "disk"),
            "CLONEGRAM_TMP_RAM": str(base / "ram"),
            "CLONEGRAM_MAX_ATTEMPTS": "1",
            "CLONEGRAM_RETRY_SLEEP": "1",
            "CLONEGRAM_PART_TIMEOUT": "10",
            "CLONEGRAM_TEST_MARKER": str(marker),
            "PATH": f"{bin_dir}:{env.get('PATH', '')}",
        }
    )
    return env, marker


def run(env, *args, timeout=30):
    return subprocess.run(
        [sys.executable, "-m", "clonegram", "worker", *args],
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def test_worker_marks_done(tmp_path):
    env, marker = setup(tmp_path)
    res = run(env, "--once")
    assert res.returncode == 0, res.stdout + res.stderr
    state = json.loads((tmp_path / "forward-state.json").read_text())
    assert state["100:001.json"]["status"] == "done"
    assert state["100:001.json"]["exit"] == 0
    assert state["100:001.json"]["timeout"] is False
    assert state["100:001.json"]["tune"] == "16/16/200ms/2"
    saved = json.loads((tmp_path / "worker-state.json").read_text())
    assert saved["state"] == "complete"
    calls = marker.read_text()
    assert "forward" in calls
    assert "--threads 16" in calls
    assert "--pool 16" in calls
    assert "--limit 2" in calls
    assert "--delay 200ms" in calls
    assert "tune=16/16/200ms/2" in res.stdout


def test_worker_marks_complete_state(tmp_path):
    env, _ = setup(tmp_path)
    res = run(env)
    assert res.returncode == 0, res.stdout + res.stderr
    assert "clone complete" in res.stdout
    saved = json.loads((tmp_path / "worker-state.json").read_text())
    assert saved["state"] == "complete"
    manifest = tmp_path / "parts2-manifest.json"
    assert saved["manifest"] == list(state.stamp(manifest))


def test_worker_marks_failed_exhausted_state(tmp_path):
    env, _ = setup(tmp_path, body="exit 1")
    env["CLONEGRAM_MAX_ATTEMPTS"] = "2"
    env["CLONEGRAM_RETRY_SLEEP"] = "1"
    res = run(env, timeout=15)
    assert res.returncode == 0, res.stdout + res.stderr
    assert "exhausted attempts" in res.stdout
    saved = json.loads((tmp_path / "worker-state.json").read_text())
    assert saved["state"] == "failed_exhausted"
    manifest = tmp_path / "parts2-manifest.json"
    assert saved["manifest"] == list(state.stamp(manifest))
    assert saved["count"] == 1
    assert saved["parts"] == ["100:001.json"]


def test_worker_auth_error_pauses_without_state(tmp_path):
    env, marker = setup(
        tmp_path,
        body='echo "Error: not authorized. please login first"; exit 1',
    )
    (tmp_path / "worker-state.json").write_text(
        json.dumps({"state": "complete", "manifest": [1, 2, 3]}),
        encoding="utf-8",
    )
    res = run(env, "--once")
    assert res.returncode == 0, res.stdout + res.stderr
    assert "auth lost" in res.stdout
    assert "clonegram login" in res.stdout
    assert (tmp_path / "pause").exists()
    auth_marker = json.loads((tmp_path / "auth-paused").read_text(encoding="utf-8"))
    assert auth_marker["pid"] > 0
    assert isinstance(auth_marker["ts"], int)
    assert (tmp_path / "paused").read_text(encoding="utf-8") == str(auth_marker["pid"])
    assert json.loads((tmp_path / "forward-state.json").read_text()) == {}
    assert not (tmp_path / "worker-state.json").exists()
    assert len(marker.read_text().splitlines()) == 1


def test_worker_auth_error_keeps_attempts(tmp_path):
    env, _ = setup(
        tmp_path,
        body='echo "Error: not authorized. please login first"; exit 1',
    )
    env["CLONEGRAM_MAX_ATTEMPTS"] = "10"
    state = {
        "100:001.json": {
            "status": "failed",
            "attempts": 6,
            "sid": 100,
            "part": 1,
        }
    }
    (tmp_path / "forward-state.json").write_text(json.dumps(state), encoding="utf-8")
    res = run(env, "--once")
    assert res.returncode == 0, res.stdout + res.stderr
    saved = json.loads((tmp_path / "forward-state.json").read_text())
    assert saved["100:001.json"]["attempts"] == 6
    assert saved["100:001.json"]["status"] == "failed"


def test_worker_invalid_tuning_uses_default(tmp_path):
    env, marker = setup(tmp_path)
    env["CLONEGRAM_TDL_THREADS"] = "99"
    res = run(env, "--once")
    assert res.returncode == 0, res.stdout + res.stderr
    assert "warning: tuning" in (res.stdout + res.stderr)
    assert "--threads 16" in marker.read_text()
    state = json.loads((tmp_path / "forward-state.json").read_text())
    assert state["100:001.json"]["tune"] == "16/16/200ms/2"


def test_worker_timeout(tmp_path):
    env, _ = setup(tmp_path, body="exec sleep 5")
    env["CLONEGRAM_PART_TIMEOUT"] = "1"
    res = run(env, "--once")
    assert res.returncode == 0, res.stdout + res.stderr
    state = json.loads((tmp_path / "forward-state.json").read_text())
    assert state["100:001.json"]["status"] == "failed"
    assert state["100:001.json"]["exit"] == 124
    assert state["100:001.json"]["timeout"] is True


def test_worker_dry_run_does_not_write_state(tmp_path):
    env, marker = setup(tmp_path)
    (tmp_path / "worker-state.json").write_text(
        json.dumps({"state": "complete", "manifest": [1, 2, 3]}),
        encoding="utf-8",
    )
    res = run(env, "--dry-run")
    assert res.returncode == 0, res.stdout + res.stderr
    assert json.loads((tmp_path / "forward-state.json").read_text()) == {}
    saved = json.loads((tmp_path / "worker-state.json").read_text())
    assert saved == {"state": "complete", "manifest": [1, 2, 3]}
    assert "--dry-run" in marker.read_text()


def test_part_matches_rejects_new_content():
    rec = {"status": "done", "count": 1, "bytes": 10, "sha256": "old"}
    assert part_matches(rec, {"count": 1, "bytes": 10, "sha256": "old"})
    assert not part_matches(rec, {"count": 1, "bytes": 10, "sha256": "new"})
    assert not part_matches(rec, {"count": 2, "bytes": 10, "sha256": "old"})


def test_part_matches_legacy_without_sha():
    rec = {"status": "done", "count": 1, "bytes": 0}
    assert part_matches(rec, {"count": 1, "bytes": 10, "sha256": "new"})


def test_build_queue_reprocesses_stale_done():
    parts = [
        {
            "sid": 100,
            "part": 1,
            "name": "001.json",
            "count": 1,
            "bytes": 10,
            "sha256": "new",
        }
    ]
    state = {
        "100:001.json": {
            "status": "done",
            "count": 1,
            "bytes": 10,
            "sha256": "old",
            "attempts": 1,
        }
    }
    queue = build_queue(parts, {"100": {"thread_id": 7}}, state, {})
    assert len(queue) == 1
    assert queue[0]["attempts"] == 1


def test_env_int_invalid_uses_default(monkeypatch):
    monkeypatch.setenv("CLONEGRAM_TEST_INT", "abc")
    assert _env_int("CLONEGRAM_TEST_INT", 7) == 7
    monkeypatch.setenv("CLONEGRAM_TEST_INT", "9")
    assert _env_int("CLONEGRAM_TEST_INT", 7) == 9


def test_env_float_rejects_invalid_and_nonfinite(monkeypatch):
    for raw in ("abc", "inf", "-inf", "nan", "-1"):
        monkeypatch.setenv("CLONEGRAM_TEST_FLOAT", raw)
        assert _env_float("CLONEGRAM_TEST_FLOAT", 7.5) == 7.5
    monkeypatch.setenv("CLONEGRAM_TEST_FLOAT", "0.25")
    assert _env_float("CLONEGRAM_TEST_FLOAT", 7.5) == 0.25


def test_env_size_accepts_suffix_and_rejects_overflow(monkeypatch):
    monkeypatch.setenv("CLONEGRAM_TEST_SIZE", "512MiB")
    assert _env_size("CLONEGRAM_TEST_SIZE", 1) == 512 << 20
    monkeypatch.setenv("CLONEGRAM_TEST_SIZE", "9" * 400)
    assert _env_size("CLONEGRAM_TEST_SIZE", 123) == 123
    monkeypatch.setenv("CLONEGRAM_TEST_SIZE", "0")
    assert _env_size("CLONEGRAM_TEST_SIZE", 123) == 123


def test_sleep_interruptible_stops_on_stop(monkeypatch):
    monkeypatch.setattr("clonegram.worker.STOP", False)
    calls = []

    def fake_sleep(seconds):
        calls.append(seconds)
        monkeypatch.setattr("clonegram.worker.STOP", True)

    monkeypatch.setattr("clonegram.worker.time.sleep", fake_sleep)
    assert sleep_interruptible(300) is False
    assert calls and calls[0] <= 0.5


def test_worker_stop_during_retry_wait(tmp_path):
    env, marker = setup(tmp_path, body="exit 1")
    env["CLONEGRAM_MAX_ATTEMPTS"] = "5"
    env["CLONEGRAM_RETRY_SLEEP"] = "300"
    env["CLONEGRAM_STOP_GRACE"] = "0.2"
    proc = subprocess.Popen(
        [sys.executable, "-m", "clonegram", "worker", "--once"],
        cwd=str(ROOT),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    deadline = time.time() + 10
    while time.time() < deadline:
        try:
            state = json.loads((tmp_path / "forward-state.json").read_text())
        except (OSError, ValueError):
            state = {}
        if state.get("100:001.json", {}).get("attempts") == 1:
            break
        time.sleep(0.05)
    assert marker.exists()
    started = time.monotonic()
    proc.send_signal(signal.SIGTERM)
    out, _ = proc.communicate(timeout=10)
    assert proc.returncode == 0, out
    assert time.monotonic() - started < 3, out
    saved = json.loads((tmp_path / "forward-state.json").read_text())
    assert saved["100:001.json"]["attempts"] == 1
    assert saved["100:001.json"]["status"] == "failed"


def test_worker_dry_run_stop_is_clean(tmp_path):
    env, marker = setup(tmp_path, body="exec sleep 30")
    env["CLONEGRAM_STOP_GRACE"] = "0.2"
    proc = subprocess.Popen(
        [sys.executable, "-m", "clonegram", "worker", "--dry-run"],
        cwd=str(ROOT),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    deadline = time.time() + 10
    while time.time() < deadline and not marker.exists():
        time.sleep(0.05)
    assert marker.exists()
    proc.send_signal(signal.SIGTERM)
    out, _ = proc.communicate(timeout=10)
    assert proc.returncode == 0, out
    assert "dry-run interrupted" in out
    assert json.loads((tmp_path / "forward-state.json").read_text()) == {}


def test_worker_marks_failed_when_tdl_missing(tmp_path):
    env, _ = setup(tmp_path)
    (tmp_path / "bin" / "tdl").unlink()
    env["PATH"] = str(tmp_path / "bin")
    res = run(env, "--once")
    assert res.returncode == 0, res.stdout + res.stderr
    state = json.loads((tmp_path / "forward-state.json").read_text())
    assert state["100:001.json"]["status"] == "failed"
    assert state["100:001.json"]["exit"] == 127


def test_worker_corrupt_state_fails_cleanly(tmp_path):
    env, _ = setup(tmp_path)
    (tmp_path / "forward-state.json").write_text("{invalid", encoding="utf-8")
    res = run(env, "--once")
    assert res.returncode == 1
    assert "invalid JSON" in (res.stdout + res.stderr)


def test_worker_fails_with_missing_thread(tmp_path):
    env, _ = setup(tmp_path)
    (tmp_path / "dest-topics.json").write_text("{}", encoding="utf-8")
    res = run(env, "--once")
    assert res.returncode == 1
    assert "without thread" in res.stdout


def test_worker_retries_failed_part_within_pass(tmp_path):
    body = """count=$(cat "$CLONEGRAM_TEST_COUNT" 2>/dev/null || echo 0)
count=$((count + 1))
echo "$count" > "$CLONEGRAM_TEST_COUNT"
if [ "$count" -lt 2 ]; then exit 1; fi
exit 0"""
    env, marker = setup(tmp_path, body=body)
    env["CLONEGRAM_MAX_ATTEMPTS"] = "3"
    env["CLONEGRAM_RETRY_SLEEP"] = "1"
    env["CLONEGRAM_TEST_COUNT"] = str(tmp_path / "attempts.txt")
    res = run(env, "--once", timeout=15)
    assert res.returncode == 0, res.stdout + res.stderr
    state = json.loads((tmp_path / "forward-state.json").read_text())
    assert state["100:001.json"]["status"] == "done"
    assert state["100:001.json"]["attempts"] == 2
    assert (tmp_path / "attempts.txt").read_text().strip() == "2"
    assert len(marker.read_text().splitlines()) == 2


def test_worker_retry_exhausts_max_attempts(tmp_path):
    env, marker = setup(tmp_path, body="exit 1")
    env["CLONEGRAM_MAX_ATTEMPTS"] = "2"
    env["CLONEGRAM_RETRY_SLEEP"] = "1"
    res = run(env, "--once", timeout=15)
    assert res.returncode == 0, res.stdout + res.stderr
    saved = json.loads((tmp_path / "forward-state.json").read_text())
    assert saved["100:001.json"]["status"] == "failed"
    assert saved["100:001.json"]["attempts"] == 2
    assert len(marker.read_text().splitlines()) == 2
    assert not (tmp_path / "pause").exists()


def test_worker_env_file_tmp_mode(tmp_path):
    env, _ = setup(tmp_path)
    env.pop("CLONEGRAM_TMP_MODE", None)
    (tmp_path / "env").write_text("CLONEGRAM_TMP_MODE=disk\n", encoding="utf-8")
    res = run(env, "--once")
    assert res.returncode == 0, res.stdout + res.stderr
    state = json.loads((tmp_path / "forward-state.json").read_text())
    assert state["100:001.json"]["tmp"] == "disk"


def test_worker_env_file_part_timeout(tmp_path):
    env, _ = setup(tmp_path, body="exec sleep 5")
    env.pop("CLONEGRAM_PART_TIMEOUT", None)
    (tmp_path / "env").write_text("CLONEGRAM_PART_TIMEOUT=1\n", encoding="utf-8")
    res = run(env, "--once")
    assert res.returncode == 0, res.stdout + res.stderr
    state = json.loads((tmp_path / "forward-state.json").read_text())
    assert state["100:001.json"]["timeout"] is True
    assert state["100:001.json"]["exit"] == 124


def test_worker_run_reads_part_timeout_after_env_load(tmp_path, monkeypatch):
    env, _ = setup(tmp_path)
    (tmp_path / "env").write_text("CLONEGRAM_PART_TIMEOUT=7\n", encoding="utf-8")
    for key, value in env.items():
        if key == "CLONEGRAM_PART_TIMEOUT":
            monkeypatch.delenv(key, raising=False)
        else:
            monkeypatch.setenv(key, value)
    monkeypatch.setattr(paths, "BASE", str(tmp_path))
    monkeypatch.setattr(paths, "PID", str(tmp_path / "worker.pid"))
    monkeypatch.setattr(paths, "LOCK", str(tmp_path / "worker.lock"))
    monkeypatch.setattr(paths, "MANIFEST", str(tmp_path / "parts2-manifest.json"))
    monkeypatch.setattr(paths, "TOPICS", str(tmp_path / "dest-topics.json"))
    monkeypatch.setattr(paths, "STATE", str(tmp_path / "forward-state.json"))
    monkeypatch.setattr(paths, "LOG_DIR", str(tmp_path / "forward-logs"))
    monkeypatch.setattr(paths, "PAUSE", str(tmp_path / "pause"))
    monkeypatch.setattr(paths, "PAUSED", str(tmp_path / "paused"))
    monkeypatch.setattr(paths, "WORKER_STATE", str(tmp_path / "worker-state.json"))
    monkeypatch.setattr(paths, "TMP_DISK", str(tmp_path / "disk"))
    monkeypatch.setattr(paths, "TMP_RAM", str(tmp_path / "ram"))
    seen = {}

    def fake_forward(part_path, dest, thread, env, timeout, *args, **kwargs):
        seen["timeout"] = timeout
        return 0, False, False

    monkeypatch.setattr(worker, "forward", fake_forward)
    monkeypatch.setattr(worker, "STOP", False)
    monkeypatch.setattr(worker.atexit, "register", lambda fn: None)
    monkeypatch.setattr(worker.signal, "signal", lambda *args: None)
    assert worker.run(["--once"]) == 0
    assert seen["timeout"] == 7


def test_worker_stop_cancels_active_block_without_state(tmp_path):
    env, marker = setup(tmp_path, body="exec sleep 30")
    env["CLONEGRAM_MAX_ATTEMPTS"] = "5"
    env["CLONEGRAM_PART_TIMEOUT"] = "60"
    env["CLONEGRAM_STOP_GRACE"] = "0.2"
    initial = {
        "100:001.json": {
            "status": "failed",
            "attempts": 2,
            "sid": 100,
            "part": 1,
        }
    }
    (tmp_path / "forward-state.json").write_text(json.dumps(initial), encoding="utf-8")
    (tmp_path / "worker-state.json").write_text(
        json.dumps({"state": "complete"}), encoding="utf-8"
    )
    proc = subprocess.Popen(
        [sys.executable, "-m", "clonegram", "worker", "--once"],
        cwd=str(ROOT),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    deadline = time.time() + 10
    while time.time() < deadline and not marker.exists():
        time.sleep(0.05)
    assert marker.exists()
    started = time.monotonic()
    proc.send_signal(signal.SIGTERM)
    out, _ = proc.communicate(timeout=10)
    elapsed = time.monotonic() - started
    assert proc.returncode == 0, out
    assert elapsed < 5, out
    assert "block interrupted" in out
    assert json.loads((tmp_path / "forward-state.json").read_text()) == initial
    assert not (tmp_path / "worker-state.json").exists()


def test_worker_tmp_ram_max_env_limits_tmpfs(tmp_path):
    env, _ = setup(tmp_path)
    env["CLONEGRAM_TMP_RAM_MAX"] = "1"
    res = run(env, "--once")
    assert res.returncode == 0, res.stdout + res.stderr
    state = json.loads((tmp_path / "forward-state.json").read_text())
    assert state["100:001.json"]["tmp"] == "disk"


def test_worker_reloads_manifest_after_pause(tmp_path):
    env, marker = setup(tmp_path)
    pause = tmp_path / "pause"
    pause.write_text("", encoding="utf-8")
    proc = subprocess.Popen(
        [sys.executable, "-m", "clonegram", "worker", "--once"],
        cwd=str(ROOT),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    deadline = time.time() + 10
    while time.time() < deadline and not (tmp_path / "paused").exists():
        time.sleep(0.05)
    assert (tmp_path / "paused").exists()
    part2 = tmp_path / "parts2" / "100" / "002.json"
    part2.write_text(
        json.dumps({"id": 1, "messages": [{"id": 6, "type": "message"}]}),
        encoding="utf-8",
    )
    manifest = [
        {
            "sid": 100,
            "part": 2,
            "name": "002.json",
            "path": str(part2),
            "count": 1,
            "bytes": 10,
            "max_bytes": 10,
            "title": "T",
        }
    ]
    next_manifest = tmp_path / "manifest.next"
    next_manifest.write_text(json.dumps(manifest), encoding="utf-8")
    os.replace(next_manifest, tmp_path / "parts2-manifest.json")
    pause.unlink()
    out, _ = proc.communicate(timeout=10)
    assert proc.returncode == 0, out
    assert "manifest reloaded" in out
    calls = marker.read_text()
    assert "002.json" in calls
    assert "001.json" not in calls
    state = json.loads((tmp_path / "forward-state.json").read_text())
    assert "100:002.json" in state


def test_worker_reloads_manifest_changed_mid_pass(tmp_path):
    env, marker = setup(tmp_path)
    part_dir = tmp_path / "parts2" / "100"
    part2 = part_dir / "002.json"
    part2.write_text(
        json.dumps({"id": 1, "messages": [{"id": 6, "type": "message"}]}),
        encoding="utf-8",
    )
    part3 = part_dir / "003.json"
    part3.write_text(
        json.dumps({"id": 1, "messages": [{"id": 7, "type": "message"}]}),
        encoding="utf-8",
    )
    manifest_a = [
        {
            "sid": 100,
            "part": index,
            "name": name,
            "path": str(part_dir / name),
            "count": 1,
            "bytes": 10,
            "max_bytes": 10,
            "title": "T",
        }
        for index, name in ((1, "001.json"), (2, "002.json"))
    ]
    tmp_manifest = tmp_path / "manifest.a"
    tmp_manifest.write_text(json.dumps(manifest_a), encoding="utf-8")
    os.replace(tmp_manifest, tmp_path / "parts2-manifest.json")
    next_manifest = tmp_path / "next-manifest.json"
    next_manifest.write_text(
        json.dumps(
            [
                {
                    "sid": 100,
                    "part": 3,
                    "name": "003.json",
                    "path": str(part3),
                    "count": 1,
                    "bytes": 10,
                    "max_bytes": 10,
                    "title": "T",
                }
            ]
        ),
        encoding="utf-8",
    )
    fake = tmp_path / "bin" / "tdl"
    fake.write_text(
        "#!/bin/sh\n"
        'echo "$@" >> "$CLONEGRAM_TEST_MARKER"\n'
        'if [ -f "$CLONEGRAM_TEST_NEXT_MANIFEST" ]; then\n'
        '  mv "$CLONEGRAM_TEST_NEXT_MANIFEST" '
        '"$CLONEGRAM_DIR/parts2-manifest.json"\n'
        "fi\n"
        "exit 0\n",
        encoding="utf-8",
    )
    fake.chmod(0o755)
    env["CLONEGRAM_TEST_NEXT_MANIFEST"] = str(next_manifest)
    res = run(env, "--once")
    assert res.returncode == 0, res.stdout + res.stderr
    assert "manifest changed" in res.stdout
    assert "manifest reloaded" in res.stdout
    calls = marker.read_text()
    assert "001.json" in calls
    assert "003.json" in calls
    assert "002.json" not in calls
    state = json.loads((tmp_path / "forward-state.json").read_text())
    assert "100:001.json" in state
    assert "100:003.json" in state
    assert "100:002.json" not in state


def test_worker_reloads_manifest_changed_on_last_block_once(tmp_path):
    env, marker = setup(tmp_path)
    part_dir = tmp_path / "parts2" / "100"
    part2 = part_dir / "002.json"
    part2.write_text(
        json.dumps({"id": 1, "messages": [{"id": 6, "type": "message"}]}),
        encoding="utf-8",
    )
    next_manifest = tmp_path / "next-manifest.json"
    next_manifest.write_text(
        json.dumps(
            [
                {
                    "sid": 100,
                    "part": 2,
                    "name": "002.json",
                    "path": str(part2),
                    "count": 1,
                    "bytes": 10,
                    "max_bytes": 10,
                    "title": "T",
                }
            ]
        ),
        encoding="utf-8",
    )
    fake = tmp_path / "bin" / "tdl"
    fake.write_text(
        "#!/bin/sh\n"
        'echo "$@" >> "$CLONEGRAM_TEST_MARKER"\n'
        'if [ -f "$CLONEGRAM_TEST_NEXT_MANIFEST" ]; then\n'
        '  mv "$CLONEGRAM_TEST_NEXT_MANIFEST" '
        '"$CLONEGRAM_DIR/parts2-manifest.json"\n'
        "fi\n"
        "exit 0\n",
        encoding="utf-8",
    )
    fake.chmod(0o755)
    env["CLONEGRAM_TEST_NEXT_MANIFEST"] = str(next_manifest)
    res = run(env, "--once")
    assert res.returncode == 0, res.stdout + res.stderr
    assert "manifest changed" in res.stdout
    assert "manifest reloaded" in res.stdout
    calls = marker.read_text()
    assert "001.json" in calls
    assert "002.json" in calls
    state = json.loads((tmp_path / "forward-state.json").read_text())
    assert "100:001.json" in state
    assert "100:002.json" in state


def test_worker_auth_pause_wins_over_manifest_reload_once(tmp_path):
    env, marker = setup(tmp_path)
    part2 = tmp_path / "parts2" / "100" / "002.json"
    part2.write_text(
        json.dumps({"id": 1, "messages": [{"id": 6, "type": "message"}]}),
        encoding="utf-8",
    )
    next_manifest = tmp_path / "next-manifest.json"
    next_manifest.write_text(
        json.dumps(
            [
                {
                    "sid": 100,
                    "part": 2,
                    "name": "002.json",
                    "path": str(part2),
                    "count": 1,
                    "bytes": 10,
                    "max_bytes": 10,
                    "title": "T",
                }
            ]
        ),
        encoding="utf-8",
    )
    fake = tmp_path / "bin" / "tdl"
    fake.write_text(
        "#!/bin/sh\n"
        'echo "$@" >> "$CLONEGRAM_TEST_MARKER"\n'
        'if [ -f "$CLONEGRAM_TEST_NEXT_MANIFEST" ]; then\n'
        '  mv "$CLONEGRAM_TEST_NEXT_MANIFEST" '
        '"$CLONEGRAM_DIR/parts2-manifest.json"\n'
        "fi\n"
        'echo "Error: not authorized. please login first"\n'
        "exit 1\n",
        encoding="utf-8",
    )
    fake.chmod(0o755)
    env["CLONEGRAM_TEST_NEXT_MANIFEST"] = str(next_manifest)
    res = run(env, "--once", timeout=10)
    assert res.returncode == 0, res.stdout + res.stderr
    assert "auth lost" in res.stdout
    assert (tmp_path / "pause").exists()
    assert json.loads((tmp_path / "forward-state.json").read_text()) == {}
    assert "manifest reloaded" not in res.stdout


def test_worker_dry_run_fails_when_tdl_fails(tmp_path):
    env, _ = setup(tmp_path, body="exit 3")
    res = run(env, "--dry-run")
    assert res.returncode == 3, res.stdout + res.stderr
    assert "dry-run: tdl failed (exit=3)" in res.stdout
    assert "dry-run complete" not in res.stdout


def test_worker_dry_run_timeout(tmp_path):
    env, _ = setup(tmp_path, body="exec sleep 5")
    env["CLONEGRAM_PART_TIMEOUT"] = "1"
    res = run(env, "--dry-run")
    assert res.returncode == 124, res.stdout + res.stderr
    assert "dry-run: tdl timeout" in res.stdout
    assert "dry-run complete" not in res.stdout


def test_worker_lock_conflict(tmp_path):
    env, _ = setup(tmp_path)
    (tmp_path / "worker-state.json").write_text(
        json.dumps({"state": "complete", "manifest": [1, 2, 3]}),
        encoding="utf-8",
    )
    lock_path = tmp_path / "worker.lock"
    with open(lock_path, "w", encoding="utf-8") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        res = run(env, "--once")
    assert res.returncode == 75
    assert "worker.lock" in res.stdout
    saved = json.loads((tmp_path / "worker-state.json").read_text())
    assert saved == {"state": "complete", "manifest": [1, 2, 3]}


def test_worker_rotates_run_log_on_start(tmp_path):
    env, _ = setup(tmp_path)
    log_path = tmp_path / "forward-run.log"
    big = b"x" * ((5 << 20) + 1)
    log_path.write_bytes(big)
    res = run(env, "--once")
    assert res.returncode == 0, res.stdout + res.stderr
    assert log_path.exists()
    assert log_path.stat().st_size == 0
    rotated = tmp_path / "forward-run.log.1"
    assert rotated.exists()
    assert rotated.stat().st_size == len(big)


def test_worker_lock_conflict_does_not_rotate_log(tmp_path):
    env, _ = setup(tmp_path)
    log_path = tmp_path / "forward-run.log"
    big = b"x" * ((5 << 20) + 1)
    log_path.write_bytes(big)
    lock_path = tmp_path / "worker.lock"
    with open(lock_path, "w", encoding="utf-8") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        res = run(env, "--once")
    assert res.returncode == 75
    assert log_path.read_bytes() == big
    assert not (tmp_path / "forward-run.log.1").exists()


def test_worker_missing_manifest_preserves_state(tmp_path):
    env, _ = setup(tmp_path)
    (tmp_path / "worker-state.json").write_text(
        json.dumps({"state": "complete", "manifest": [1, 2, 3]}),
        encoding="utf-8",
    )
    (tmp_path / "parts2-manifest.json").unlink()
    res = run(env, "--once")
    assert res.returncode == 1
    assert "missing" in res.stdout
    saved = json.loads((tmp_path / "worker-state.json").read_text())
    assert saved == {"state": "complete", "manifest": [1, 2, 3]}


def test_worker_tmpfs_insufficient_preserves_contract_code(tmp_path):
    env, _ = setup(tmp_path)
    env["CLONEGRAM_TMP_MODE"] = "tmpfs"
    manifest_path = tmp_path / "parts2-manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest[0]["max_bytes"] = 10**18
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    res = run(env, "--once")
    assert res.returncode == 0, res.stdout + res.stderr
    state = json.loads((tmp_path / "forward-state.json").read_text())
    rec = state["100:001.json"]
    assert rec["status"] == "failed"
    assert rec["exit"] == 126
    assert rec["error"] == "tmpfs_insuficiente"
    assert "insufficient tmpfs" in res.stdout


def test_worker_tmp_modes(tmp_path):
    for mode, expected in (("disk", "disk"), ("tmpfs", "ram")):
        base = tmp_path / mode
        base.mkdir()
        env, _ = setup(base)
        env["CLONEGRAM_TMP_MODE"] = mode
        res = run(env, "--once")
        assert res.returncode == 0, res.stdout + res.stderr
        state = json.loads((base / "forward-state.json").read_text())
        assert state["100:001.json"]["tmp"] == expected
