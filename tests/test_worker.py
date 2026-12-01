import fcntl
import json
import os
import subprocess
import sys
from pathlib import Path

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
        f'#!/bin/sh\necho "$@" >> "$TGCLONE_TEST_MARKER"\n{body}\n',
        encoding="utf-8",
    )
    tdl.chmod(0o755)

    marker = base / "calls.txt"
    env = os.environ.copy()
    env.update(
        {
            "TGCLONE_DIR": str(base),
            "TGCLONE_ENV_FILE": str(base / "env"),
            "TGCLONE_DEST_ID": "999",
            "TGCLONE_TMP_DISK": str(base / "disk"),
            "TGCLONE_TMP_RAM": str(base / "ram"),
            "TGCLONE_MAX_ATTEMPTS": "1",
            "TGCLONE_RETRY_SLEEP": "1",
            "TGCLONE_PART_TIMEOUT": "10",
            "TGCLONE_TEST_MARKER": str(marker),
            "PATH": f"{bin_dir}:{env.get('PATH', '')}",
        }
    )
    return env, marker


def run(env, *args, timeout=30):
    return subprocess.run(
        [sys.executable, "-m", "tgclone", "worker", *args],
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
    assert "forward" in marker.read_text()


def test_worker_timeout(tmp_path):
    env, _ = setup(tmp_path, body="exec sleep 5")
    env["TGCLONE_PART_TIMEOUT"] = "1"
    res = run(env, "--once")
    assert res.returncode == 0, res.stdout + res.stderr
    state = json.loads((tmp_path / "forward-state.json").read_text())
    assert state["100:001.json"]["status"] == "failed"
    assert state["100:001.json"]["exit"] == 124
    assert state["100:001.json"]["timeout"] is True


def test_worker_dry_run_does_not_write_state(tmp_path):
    env, marker = setup(tmp_path)
    res = run(env, "--dry-run")
    assert res.returncode == 0, res.stdout + res.stderr
    assert json.loads((tmp_path / "forward-state.json").read_text()) == {}
    assert "--dry-run" in marker.read_text()


def test_worker_lock_conflict(tmp_path):
    env, _ = setup(tmp_path)
    lock_path = tmp_path / "worker.lock"
    with open(lock_path, "w", encoding="utf-8") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        res = run(env, "--once")
    assert res.returncode == 75
    assert "worker.lock" in res.stdout


def test_worker_tmp_modes(tmp_path):
    for mode, expected in (("disk", "disk"), ("tmpfs", "ram")):
        base = tmp_path / mode
        base.mkdir()
        env, _ = setup(base)
        env["TGCLONE_TMP_MODE"] = mode
        res = run(env, "--once")
        assert res.returncode == 0, res.stdout + res.stderr
        state = json.loads((base / "forward-state.json").read_text())
        assert state["100:001.json"]["tmp"] == expected
