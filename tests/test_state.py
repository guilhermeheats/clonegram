from clonegram.state import done_keys, load, save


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
