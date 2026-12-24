import json
import os
import subprocess
import sys
from pathlib import Path

from clonegram import __version__

ROOT = Path(__file__).resolve().parents[1]


def run_cli(tmp_path, *args):
    env = os.environ.copy()
    env.update(
        {
            "CLONEGRAM_DIR": str(tmp_path),
            "CLONEGRAM_ENV_FILE": str(tmp_path / "env"),
            "CLONEGRAM_UNIT": "clonegram-test-none",
            "CLONEGRAM_SESSION": "clonegram-test-none",
        }
    )
    return subprocess.run(
        [sys.executable, "-m", "clonegram", *args],
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )


def test_status_json(tmp_path):
    (tmp_path / "parts2-manifest.json").write_text(
        json.dumps(
            [
                {
                    "sid": 1,
                    "part": 1,
                    "name": "001.json",
                    "path": "x",
                    "count": 2,
                    "bytes": 100,
                    "max_bytes": 50,
                    "title": "T",
                }
            ]
        ),
        encoding="utf-8",
    )
    (tmp_path / "forward-state.json").write_text(
        json.dumps({"1:001.json": {"status": "done", "bytes": 100}}),
        encoding="utf-8",
    )
    res = run_cli(tmp_path, "status", "--json")
    assert res.returncode in (0, 1)
    data = json.loads(res.stdout)
    assert data["version"] == __version__
    assert data["total_parts"] == 1
    assert data["done_parts"] == 1
    assert data["percent"] == 100.0
    assert data["running"] is False
    assert data["paused"] is False


def test_pause_resume(tmp_path):
    res = run_cli(tmp_path, "pause")
    assert res.returncode == 0
    assert (tmp_path / "pause").exists()
    status = json.loads(run_cli(tmp_path, "status", "--json").stdout)
    assert status["paused"] is True
    res = run_cli(tmp_path, "resume")
    assert res.returncode == 0
    assert not (tmp_path / "pause").exists()
    status = json.loads(run_cli(tmp_path, "status", "--json").stdout)
    assert status["paused"] is False


def test_status_last_falls_back_to_part_log(tmp_path):
    logs = tmp_path / "forward-logs"
    logs.mkdir()
    (logs / "1-1.log").write_text("ultima linha tdl\n", encoding="utf-8")
    res = run_cli(tmp_path, "status", "--json")
    data = json.loads(res.stdout)
    assert data["last"] == "ultima linha tdl"


def test_deep_verify_accepts_yes_flag(tmp_path):
    res = run_cli(tmp_path, "deep-verify", "1", "-y")
    assert "unrecognized arguments" not in res.stderr


def test_start_dry_run_is_accepted(tmp_path):
    res = run_cli(tmp_path, "start", "--dry-run")
    assert "unrecognized arguments" not in res.stderr


def test_restart_command_exists(tmp_path):
    res = run_cli(tmp_path, "restart")
    assert "invalid choice" not in res.stderr


def test_logs_command_reads_forward_log(tmp_path):
    (tmp_path / "forward-run.log").write_text("linha1\nlinha2\n", encoding="utf-8")
    res = run_cli(tmp_path, "logs", "5")
    assert res.returncode == 0, res.stderr
    assert "linha2" in res.stdout


def test_logs_command_strips_ansi_and_filters(tmp_path):
    raw = "\x1b[31mERROR failed\x1b[0m\nWARN SKIP retry\nINFO ready\n"
    log = tmp_path / "forward-run.log"
    log.write_text(raw, encoding="utf-8")
    res = run_cli(tmp_path, "logs", "10")
    assert res.returncode == 0, res.stderr
    assert "ERROR failed" in res.stdout
    assert "\x1b" not in res.stdout
    assert log.read_bytes().decode("utf-8") == raw
    res = run_cli(tmp_path, "logs", "--errors", "--last", "2")
    assert res.returncode == 0, res.stderr
    assert res.stdout.strip() == "ERROR failed"
    res = run_cli(tmp_path, "logs", "--grep", "RETRY", "10")
    assert res.returncode == 0, res.stderr
    assert res.stdout.strip() == "WARN SKIP retry"
    res = run_cli(tmp_path, "logs", "--errors", "--level", "info")
    assert res.returncode == 2
    assert res.stderr


def test_reset_no_restart_flag_in_help(tmp_path):
    res = run_cli(tmp_path, "reset-topic", "--help")
    assert res.returncode == 0
    assert "--no-restart" in res.stdout


def test_status_ignores_state_outside_manifest(tmp_path):
    (tmp_path / "parts2-manifest.json").write_text(
        json.dumps(
            [
                {
                    "sid": 1,
                    "part": 1,
                    "name": "001.json",
                    "count": 2,
                    "bytes": 100,
                    "max_bytes": 50,
                    "title": "T",
                }
            ]
        ),
        encoding="utf-8",
    )
    (tmp_path / "forward-state.json").write_text(
        json.dumps(
            {
                "1:001.json": {"status": "done", "bytes": 0},
                "9:999.json": {"status": "done", "bytes": 999},
                "9:1000.json": {"status": "failed", "bytes": 1},
            }
        ),
        encoding="utf-8",
    )
    res = run_cli(tmp_path, "status", "--json")
    data = json.loads(res.stdout)
    assert data["done_parts"] == 1
    assert data["done_bytes"] == 100
    assert data["failed_parts"] == 0
    assert data["percent"] == 100.0


def test_env_file_dir_loaded_before_imports(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    (data / "parts2-manifest.json").write_text(
        json.dumps(
            [
                {
                    "sid": 7,
                    "part": 1,
                    "name": "001.json",
                    "count": 1,
                    "bytes": 10,
                    "max_bytes": 10,
                    "title": "T",
                }
            ]
        ),
        encoding="utf-8",
    )
    (data / "forward-state.json").write_text("{}", encoding="utf-8")
    env_file = tmp_path / "env"
    env_file.write_text(f"CLONEGRAM_DIR={data}\n", encoding="utf-8")

    env = os.environ.copy()
    env.pop("CLONEGRAM_DIR", None)
    env.update(
        {
            "HOME": str(tmp_path / "home"),
            "CLONEGRAM_ENV_FILE": str(env_file),
            "CLONEGRAM_UNIT": "clonegram-test-none",
            "CLONEGRAM_SESSION": "clonegram-test-none",
        }
    )
    res = subprocess.run(
        [sys.executable, "-m", "clonegram", "status", "--json"],
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    result = json.loads(res.stdout)
    assert result["total_parts"] == 1
    assert result["total_bytes"] == 10


def test_bootstrap_dry_run(tmp_path):
    (tmp_path / "full-raw.json").write_text(
        json.dumps({"messages": [{"id": 1, "raw": {"Message": "x"}}]}),
        encoding="utf-8",
    )
    (tmp_path / "source-topics.json").write_text("[]", encoding="utf-8")
    res = run_cli(tmp_path, "bootstrap", "--dry-run", "--size", "1GiB")
    assert res.returncode == 0, res.stderr
    assert "blocos:" in res.stdout


def test_bootstrap_dry_run_refuses_large_block(tmp_path):
    (tmp_path / "full-raw.json").write_text(
        json.dumps({"messages": [{"id": 1, "raw": {"Message": "x"}}]}),
        encoding="utf-8",
    )
    (tmp_path / "source-topics.json").write_text("[]", encoding="utf-8")
    res = run_cli(tmp_path, "bootstrap", "--dry-run", "--size", "8GiB")
    assert res.returncode != 0
    assert "excede" in res.stderr
