import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run_cli(tmp_path, *args):
    env = os.environ.copy()
    env.update(
        {
            "TGCLONE_DIR": str(tmp_path),
            "TGCLONE_ENV_FILE": str(tmp_path / "env"),
            "TGCLONE_UNIT": "tgclone-test-none",
            "TGCLONE_SESSION": "tgclone-test-none",
        }
    )
    return subprocess.run(
        [sys.executable, "-m", "tgclone", *args],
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
    assert data["total_parts"] == 1
    assert data["done_parts"] == 1
    assert data["percent"] == 100.0
    assert data["running"] is False


def test_pause_resume(tmp_path):
    res = run_cli(tmp_path, "pause")
    assert res.returncode == 0
    assert (tmp_path / "pause").exists()
    res = run_cli(tmp_path, "resume")
    assert res.returncode == 0
    assert not (tmp_path / "pause").exists()
