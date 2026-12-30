import atexit
import os
import shutil
import sys
import tempfile

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

_TMP_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None
_SESSION_TMP = tempfile.mkdtemp(prefix="clonegram-tests-", dir=_TMP_BASE)
atexit.register(shutil.rmtree, _SESSION_TMP, ignore_errors=True)

for _name in list(os.environ):
    if _name.startswith("CLONEGRAM_"):
        os.environ.pop(_name, None)

for _subdir in ("home", "config", "data", "state", "cache", "run"):
    os.makedirs(os.path.join(_SESSION_TMP, _subdir), mode=0o700, exist_ok=True)
os.environ["HOME"] = os.path.join(_SESSION_TMP, "home")
os.environ["XDG_CONFIG_HOME"] = os.path.join(_SESSION_TMP, "config")
os.environ["XDG_DATA_HOME"] = os.path.join(_SESSION_TMP, "data")
os.environ["XDG_STATE_HOME"] = os.path.join(_SESSION_TMP, "state")
os.environ["XDG_CACHE_HOME"] = os.path.join(_SESSION_TMP, "cache")
os.environ["XDG_RUNTIME_DIR"] = os.path.join(_SESSION_TMP, "run")
os.umask(0o077)


@pytest.fixture(autouse=True)
def _isolate_environment(tmp_path, monkeypatch):
    root = tmp_path / "_isolated"
    root.mkdir(mode=0o700)
    home = root / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    for var, name in (
        ("XDG_CONFIG_HOME", "config"),
        ("XDG_DATA_HOME", "data"),
        ("XDG_STATE_HOME", "state"),
        ("XDG_CACHE_HOME", "cache"),
        ("XDG_RUNTIME_DIR", "run"),
    ):
        path = root / name
        path.mkdir(mode=0o700)
        monkeypatch.setenv(var, str(path))
    for name in list(os.environ):
        if name.startswith("CLONEGRAM_"):
            monkeypatch.delenv(name, raising=False)
