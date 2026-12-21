from clonegram.state import (
    done_keys,
    is_done,
    load,
    part_matches,
    save,
    stamp,
    valid_worker_state,
)


def test_roundtrip(tmp_path):
    path = tmp_path / "state.json"
    assert load(str(path)) == {}
    save(str(path), {"a": {"status": "done", "bytes": 1}})
    assert load(str(path))["a"]["status"] == "done"


def test_done_keys(tmp_path):
    state = {
        "a": {"status": "done"},
        "b": {"status": "failed"},
    }
    assert done_keys(state) == {"a"}


def test_is_done_checks_status_and_part():
    part = {"count": 1, "bytes": 10, "sha256": "new"}
    assert is_done({"status": "done", "count": 1, "bytes": 10, "sha256": "new"}, part)
    assert not is_done(
        {"status": "failed", "count": 1, "bytes": 10, "sha256": "new"}, part
    )
    assert not is_done(
        {"status": "done", "count": 1, "bytes": 10, "sha256": "old"}, part
    )
    assert part_matches({"count": 1, "bytes": 0}, part)


def test_valid_worker_state_matches_manifest_stamp(tmp_path):
    manifest = tmp_path / "manifest.json"
    manifest.write_text("[]", encoding="utf-8")
    data = {"state": "complete", "manifest": list(stamp(manifest))}
    assert valid_worker_state(data, str(manifest)) == data
    assert valid_worker_state({"state": "complete"}, str(manifest)) == {}
    assert (
        valid_worker_state({"state": "complete", "manifest": [1, 2, 3]}, str(manifest))
        == {}
    )
    assert valid_worker_state(data, str(tmp_path / "missing.json")) == {}
