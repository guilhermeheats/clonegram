import json

import pytest

from clonegram import bootstrap, paths
from clonegram.bootstrap import _changed_sids, _topics_ready, block_bytes


def test_block_bytes_gb():
    assert block_bytes(1, 0) == 1 << 30


def test_block_bytes_mb():
    assert block_bytes(0, 500) == 500 << 20


def test_block_bytes_mixed():
    assert block_bytes(1, 512) == (1 << 30) + (512 << 20)


def test_block_bytes_zero():
    with pytest.raises(SystemExit):
        block_bytes(0, 0)


def test_block_bytes_negative():
    with pytest.raises(SystemExit):
        block_bytes(-1, 0)


def test_topics_ready():
    manifest = [{"sid": 1, "name": "001.json"}, {"sid": 2, "name": "001.json"}]
    assert not _topics_ready(manifest, {"1": {"thread_id": 10}})
    assert _topics_ready(manifest, {"1": {"thread_id": 10}, "2": {"thread_id": 11}})
    assert not _topics_ready([], {})
    assert not _topics_ready(manifest, [])


def test_changed_sids_detects_content_change():
    old = [{"sid": 1, "name": "001.json", "count": 2, "bytes": 10, "sha256": "a"}]
    new = [{"sid": 1, "name": "001.json", "count": 3, "bytes": 10, "sha256": "b"}]
    assert _changed_sids(old, new) == {1}
    assert _changed_sids(old, old) == set()
    assert _changed_sids([], new) == {1}
    assert _changed_sids(old, []) == {1}


def _setup(tmp_path, monkeypatch, messages):
    raw = tmp_path / "full-raw.json"
    raw.write_text(json.dumps({"messages": messages}), encoding="utf-8")
    (tmp_path / "source-topics.json").write_text(
        json.dumps([{"id": 100, "title": "T"}]), encoding="utf-8"
    )
    monkeypatch.setattr(paths, "RAW", str(raw))
    monkeypatch.setattr(paths, "SOURCE_TOPICS", str(tmp_path / "source-topics.json"))
    monkeypatch.setattr(paths, "UNITS", str(tmp_path / "units.json"))
    monkeypatch.setattr(paths, "MANIFEST", str(tmp_path / "manifest.json"))
    monkeypatch.setattr(paths, "STATE", str(tmp_path / "state.json"))
    return raw


def _messages(*sizes):
    sizes = sizes or (3 << 30, 1 << 30)
    messages = [{"id": 100, "raw": {"Message": "topico"}}]
    for index, size in enumerate(sizes, start=1):
        messages.append(
            {
                "id": index,
                "raw": {
                    "ReplyTo": {"ReplyToTopID": 100},
                    "Media": {"Document": {"Size": size}},
                },
            }
        )
    return messages


def test_resolve_size_defaults_and_guards():
    assert bootstrap.resolve_size() == 2 << 30
    assert bootstrap.resolve_size("512MiB") == 512 << 20
    assert bootstrap.resolve_size(block_gb=1, block_mb=512) == (1 << 30) + (512 << 20)
    with pytest.raises(SystemExit):
        bootstrap.resolve_size("8GiB")
    with pytest.raises(SystemExit):
        bootstrap.resolve_size("2GiB", block_gb=1)


def test_plan_blocks_and_stats(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch, _messages(3 << 30, 1 << 30))
    data = bootstrap.plan("1GiB")
    assert data["topics"] == 1
    assert data["blocks"] == 2
    assert data["max"] == 3 << 30
    assert data["over_4gib"] == 0
    assert data["done_affected"] == 0


def test_plan_uses_units_index_without_rescan(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch, _messages(3 << 30, 1 << 30))
    bootstrap.plan("1GiB")
    monkeypatch.setattr(
        bootstrap.partition,
        "scan",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("rescan")),
    )
    data = bootstrap.plan("1GiB")
    assert data["blocks"] == 2


def test_plan_detects_done_affected(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch, _messages(1 << 30, 1 << 30, 1 << 30))
    manifest = [
        {"sid": 100, "name": "001.json", "bytes": 1 << 30, "count": 1, "sha256": "x"},
        {"sid": 100, "name": "002.json", "bytes": 1 << 30, "count": 1, "sha256": "x"},
        {"sid": 100, "name": "003.json", "bytes": 1 << 30, "count": 2, "sha256": "x"},
    ]
    (tmp_path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    (tmp_path / "state.json").write_text(
        json.dumps({"100:001.json": {"status": "done", "bytes": 1 << 30, "count": 1}}),
        encoding="utf-8",
    )
    same = bootstrap.plan("1GiB")
    assert same["blocks"] == 3
    assert same["done_affected"] == 0

    changed = bootstrap.plan("2GiB")
    assert changed["blocks"] == 2
    assert changed["done_affected"] == 1
    assert changed["changed_sids"] == 1


def test_plan_no_split_refuses_large_topic(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch, _messages(5 << 30))
    with pytest.raises(SystemExit) as exc:
        bootstrap.plan(split=False)
    assert "no-split" in str(exc.value)


def test_dry_run_json(tmp_path, monkeypatch, capsys):
    _setup(tmp_path, monkeypatch, _messages())
    assert bootstrap.dry_run(size="1GiB", as_json=True) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["blocks"] == 2
    assert data["size_human"] == "1GiB"
