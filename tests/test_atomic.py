import json
import stat

import pytest

from clonegram import atomic


def test_atomic_write_json_creates_parent_and_modes(tmp_path):
    path = tmp_path / "sub" / "x.json"
    atomic.atomic_write_json(path, {"a": 1}, indent=2)
    assert json.loads(path.read_text(encoding="utf-8")) == {"a": 1}
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    path.chmod(0o640)
    atomic.atomic_write_json(path, {"a": 2})
    assert stat.S_IMODE(path.stat().st_mode) == 0o640
    atomic.atomic_write_json(path, {"a": 3}, mode=0o600)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert not list(path.parent.glob(".*.tmp"))


def test_atomic_write_failure_preserves_old_file(tmp_path, monkeypatch):
    path = tmp_path / "x.json"
    atomic.atomic_write_json(path, {"a": 1})

    def fail_replace(_src, _dst):
        raise OSError("disk full")

    monkeypatch.setattr(atomic.os, "replace", fail_replace)
    with pytest.raises(OSError):
        atomic.atomic_write_json(path, {"a": 2})
    assert json.loads(path.read_text(encoding="utf-8")) == {"a": 1}
    assert not list(tmp_path.glob(".*.tmp"))


def test_atomic_write_failure_during_fsync_preserves_old_file(tmp_path, monkeypatch):
    path = tmp_path / "x.json"
    atomic.atomic_write_json(path, {"a": 1})

    def fail_fsync(_fd):
        raise OSError("io error")

    monkeypatch.setattr(atomic.os, "fsync", fail_fsync)
    with pytest.raises(OSError):
        atomic.atomic_write_json(path, {"a": 2})
    assert json.loads(path.read_text(encoding="utf-8")) == {"a": 1}
    assert not list(tmp_path.glob(".*.tmp"))
