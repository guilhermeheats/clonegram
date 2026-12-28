import json
import stat
from pathlib import Path
from types import SimpleNamespace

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
    messages = [{"id": 100, "raw": {"Message": "topic"}}]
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


def test_plan_ignores_stale_done_state(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch, _messages(1 << 30, 1 << 30, 1 << 30))
    manifest = [
        {"sid": 100, "name": "001.json", "bytes": 1 << 30, "count": 1, "sha256": "x"},
        {"sid": 100, "name": "002.json", "bytes": 1 << 30, "count": 1, "sha256": "x"},
        {"sid": 100, "name": "003.json", "bytes": 1 << 30, "count": 2, "sha256": "x"},
    ]
    (tmp_path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    (tmp_path / "state.json").write_text(
        json.dumps(
            {
                "100:001.json": {
                    "status": "done",
                    "bytes": 1 << 30,
                    "count": 1,
                    "sha256": "old",
                }
            }
        ),
        encoding="utf-8",
    )
    changed = bootstrap.plan("2GiB")
    assert changed["changed_sids"] == 1
    assert changed["done_affected"] == 0


def test_plan_counts_done_when_manifest_missing(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch, _messages(3 << 30))
    (tmp_path / "state.json").write_text(
        json.dumps({"100:001.json": {"status": "done", "bytes": 1 << 30, "count": 1}}),
        encoding="utf-8",
    )
    data = bootstrap.plan("2GiB")
    assert data["changed_sids"] == 1
    assert data["done_affected"] == 1


def test_plan_ignores_failed_without_old_manifest(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch, _messages(3 << 30))
    (tmp_path / "state.json").write_text(
        json.dumps({"100:001.json": {"status": "failed", "attempts": 1}}),
        encoding="utf-8",
    )
    data = bootstrap.plan("2GiB")
    assert data["changed_sids"] == 1
    assert data["done_affected"] == 0


def test_export_raw_atomic_preserves_old_on_failure(tmp_path, monkeypatch, capsys):
    raw = tmp_path / "full-raw.json"
    raw.write_text('{"old": true}', encoding="utf-8")
    monkeypatch.setattr(paths, "RAW", str(raw))

    def fail(_source, out_path):
        Path(out_path).write_text("partial", encoding="utf-8")
        return SimpleNamespace(returncode=1, stderr="failure")

    monkeypatch.setattr(bootstrap.tdl, "export_chat", fail)
    assert bootstrap._export_raw(999) is False
    assert raw.read_text(encoding="utf-8") == '{"old": true}'
    assert not list(tmp_path.glob(".*full-raw.json.*.tmp"))
    assert "export failed" in capsys.readouterr().out


def test_export_raw_atomic_replaces_on_success(tmp_path, monkeypatch):
    raw = tmp_path / "full-raw.json"
    raw.write_text('{"old": true}', encoding="utf-8")
    monkeypatch.setattr(paths, "RAW", str(raw))

    def ok(_source, out_path):
        Path(out_path).write_text('{"messages": []}', encoding="utf-8")
        return SimpleNamespace(returncode=0, stderr="")

    monkeypatch.setattr(bootstrap.tdl, "export_chat", ok)
    assert bootstrap._export_raw(999) is True
    assert raw.read_text(encoding="utf-8") == '{"messages": []}'
    assert not list(tmp_path.glob(".*full-raw.json.*.tmp"))


def test_export_raw_preserves_private_mode(tmp_path, monkeypatch):
    raw = tmp_path / "full-raw.json"
    raw.write_text('{"messages": []}', encoding="utf-8")
    raw.chmod(0o600)
    monkeypatch.setattr(paths, "RAW", str(raw))

    def ok(_source, out_path):
        Path(out_path).write_text('{"messages": []}', encoding="utf-8")
        return SimpleNamespace(returncode=0, stderr="")

    monkeypatch.setattr(bootstrap.tdl, "export_chat", ok)
    assert bootstrap._export_raw(999) is True
    assert stat.S_IMODE(raw.stat().st_mode) == 0o600


def test_export_raw_rejects_empty_and_invalid_json(tmp_path, monkeypatch, capsys):
    raw = tmp_path / "full-raw.json"
    raw.write_text('{"old": true}', encoding="utf-8")
    monkeypatch.setattr(paths, "RAW", str(raw))

    def empty(_source, out_path):
        Path(out_path).write_text("", encoding="utf-8")
        return SimpleNamespace(returncode=0, stderr="")

    monkeypatch.setattr(bootstrap.tdl, "export_chat", empty)
    assert bootstrap._export_raw(999) is False
    assert raw.read_text(encoding="utf-8") == '{"old": true}'
    assert "empty export" in capsys.readouterr().out

    def invalid(_source, out_path):
        Path(out_path).write_text("{", encoding="utf-8")
        return SimpleNamespace(returncode=0, stderr="")

    monkeypatch.setattr(bootstrap.tdl, "export_chat", invalid)
    assert bootstrap._export_raw(999) is False
    assert raw.read_text(encoding="utf-8") == '{"old": true}'
    assert "invalid export JSON" in capsys.readouterr().out

    for payload in (
        '{"messages": [{"id": 1}',
        '{"messages": []',
        '{"messages": [1]}',
    ):

        def bad(_source, out_path, data=payload):
            Path(out_path).write_text(data, encoding="utf-8")
            return SimpleNamespace(returncode=0, stderr="")

        monkeypatch.setattr(bootstrap.tdl, "export_chat", bad)
        assert bootstrap._export_raw(999) is False
        assert raw.read_text(encoding="utf-8") == '{"old": true}'
        assert "invalid export JSON" in capsys.readouterr().out
    assert not list(tmp_path.glob(".*full-raw.json.*.tmp"))


def test_collect_source_topics_preserves_old_on_failure(tmp_path, monkeypatch):
    chats = tmp_path / "chats.json"
    chats.write_text('[{"old": true}]', encoding="utf-8")
    monkeypatch.setattr(paths, "CHATS", str(chats))

    def fail(out_path):
        Path(out_path).write_text("partial", encoding="utf-8")
        return SimpleNamespace(returncode=1, stderr="")

    monkeypatch.setattr(bootstrap.tdl, "chat_ls", fail)
    assert bootstrap._collect_source_topics(999) is None
    assert chats.read_text(encoding="utf-8") == '[{"old": true}]'
    assert not list(tmp_path.glob(".*chats.json.*.tmp"))


def test_collect_source_topics_rejects_invalid_and_missing(
    tmp_path, monkeypatch, capsys
):
    chats = tmp_path / "chats.json"
    chats.write_text("[]", encoding="utf-8")
    monkeypatch.setattr(paths, "CHATS", str(chats))

    def invalid(out_path):
        Path(out_path).write_text("{", encoding="utf-8")
        return SimpleNamespace(returncode=0, stderr="")

    monkeypatch.setattr(bootstrap.tdl, "chat_ls", invalid)
    assert bootstrap._collect_source_topics(999) is None
    assert "invalid chats" in capsys.readouterr().out
    assert chats.read_text(encoding="utf-8") == "[]"

    for payload in ("null", "{}", "[1]"):

        def bad_format(out_path, data=payload):
            Path(out_path).write_text(data, encoding="utf-8")
            return SimpleNamespace(returncode=0, stderr="")

        monkeypatch.setattr(bootstrap.tdl, "chat_ls", bad_format)
        assert bootstrap._collect_source_topics(999) is None
        assert "invalid chats" in capsys.readouterr().out
        assert chats.read_text(encoding="utf-8") == "[]"

    def missing(out_path):
        Path(out_path).write_text(
            json.dumps([{"id": 1, "topics": [{"id": 1, "title": "T"}]}]),
            encoding="utf-8",
        )
        return SimpleNamespace(returncode=0, stderr="")

    monkeypatch.setattr(bootstrap.tdl, "chat_ls", missing)
    assert bootstrap._collect_source_topics(999) is None
    assert "not found" in capsys.readouterr().out
    assert chats.read_text(encoding="utf-8") == "[]"

    def no_topics(out_path):
        Path(out_path).write_text(
            json.dumps([{"id": 999, "topics": []}]),
            encoding="utf-8",
        )
        return SimpleNamespace(returncode=0, stderr="")

    monkeypatch.setattr(bootstrap.tdl, "chat_ls", no_topics)
    assert bootstrap._collect_source_topics(999) is None
    assert "has no topics" in capsys.readouterr().out
    assert chats.read_text(encoding="utf-8") == "[]"
    assert not list(tmp_path.glob(".*chats.json.*.tmp"))


def test_collect_source_topics_atomic_on_success(tmp_path, monkeypatch):
    chats = tmp_path / "chats.json"
    chats.write_text("[]", encoding="utf-8")
    monkeypatch.setattr(paths, "CHATS", str(chats))
    topics = [{"id": 1, "title": "T"}]

    def ok(out_path):
        Path(out_path).write_text(
            json.dumps([{"id": 999, "topics": topics}]),
            encoding="utf-8",
        )
        return SimpleNamespace(returncode=0, stderr="")

    monkeypatch.setattr(bootstrap.tdl, "chat_ls", ok)
    assert bootstrap._collect_source_topics(999) == topics
    saved = json.loads(chats.read_text(encoding="utf-8"))
    assert saved[0]["id"] == 999
    assert not list(tmp_path.glob(".*chats.json.*.tmp"))


def test_dry_run_json(tmp_path, monkeypatch, capsys):
    _setup(tmp_path, monkeypatch, _messages())
    assert bootstrap.dry_run(size="1GiB", as_json=True) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["blocks"] == 2
    assert data["size_human"] == "1GiB"


def _content_setup(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch, _messages(1 << 30, 1 << 30, 1 << 30))
    monkeypatch.setattr(paths, "BASE", str(tmp_path))
    manifest_path = tmp_path / "parts2-manifest.json"
    monkeypatch.setattr(paths, "MANIFEST", str(manifest_path))
    monkeypatch.setattr(bootstrap.config, "source_id", lambda: 999)
    parts_dir = tmp_path / "parts2" / "100"
    parts_dir.mkdir(parents=True)
    (parts_dir / "001.json").write_text(
        json.dumps(
            {
                "id": 999,
                "messages": [
                    {"id": 1, "type": "message"},
                    {"id": 2, "type": "message"},
                ],
            }
        ),
        encoding="utf-8",
    )
    (parts_dir / "002.json").write_text(
        json.dumps({"id": 999, "messages": [{"id": 3, "type": "message"}]}),
        encoding="utf-8",
    )
    manifest = [
        {
            "sid": 100,
            "part": 1,
            "name": "001.json",
            "count": 2,
            "bytes": 2 << 30,
            "title": "T",
        },
        {
            "sid": 100,
            "part": 2,
            "name": "002.json",
            "count": 1,
            "bytes": 1 << 30,
            "title": "T",
        },
    ]
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    (tmp_path / "state.json").write_text(
        json.dumps(
            {
                "100:001.json": {"status": "done", "count": 2, "bytes": 2 << 30},
                "100:002.json": {"status": "failed", "count": 1, "bytes": 1 << 30},
            }
        ),
        encoding="utf-8",
    )


def test_content_plan_preserves_done_and_repacks_rest(tmp_path, monkeypatch):
    _content_setup(tmp_path, monkeypatch)
    data = bootstrap.plan("1GiB", content_aware=True)
    assert data["content_aware"] is True
    assert data["done_affected"] == 0
    assert data["done_preserved"] == 1
    assert data["new_blocks"] == 1
    assert data["blocks"] == 2
    assert data["bytes"] == 3 << 30
    assert data["max"] == 2 << 30


def test_content_manifest_preserves_payload_and_state(tmp_path, monkeypatch):
    _content_setup(tmp_path, monkeypatch)
    titles = {100: "T"}
    topics_map, _, _ = bootstrap.partition.scan(paths.RAW, titles)
    old_manifest = json.loads(open(paths.MANIFEST, encoding="utf-8").read())
    old_state = json.loads((tmp_path / "state.json").read_text())
    parts, payloads, keys, preserved, new_blocks = bootstrap._content_manifest(
        topics_map, titles, 999, 1 << 30, old_manifest, old_state
    )
    assert [part["name"] for part in parts] == ["001.json", "003.json"]
    assert keys == {"100:001.json"}
    assert preserved == 1
    assert new_blocks == 1
    state = bootstrap._content_state(old_state, keys)
    assert state == {"100:001.json": old_state["100:001.json"]}
    payload_map = {name: payload for _sid, name, payload in payloads}
    new_payload = json.loads(payload_map["003.json"])
    assert [msg["id"] for msg in new_payload["messages"]] == [3, 100]


def test_content_plan_requires_split(tmp_path, monkeypatch):
    _content_setup(tmp_path, monkeypatch)
    with pytest.raises(SystemExit) as exc:
        bootstrap.plan(split=False, content_aware=True)
    assert "content-aware" in str(exc.value)


def test_run_generates_signatures_in_single_scan(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch, _messages(3 << 30))
    monkeypatch.setenv("CLONEGRAM_SOURCE_ID", "999")
    sigs = tmp_path / "signatures.json"
    topics_manifest = tmp_path / "topics-manifest.json"
    topics = tmp_path / "dest-topics.json"
    monkeypatch.setattr(paths, "BASE", str(tmp_path))
    monkeypatch.setattr(paths, "MANIFEST", str(tmp_path / "parts2-manifest.json"))
    monkeypatch.setattr(paths, "SIGS", str(sigs))
    monkeypatch.setattr(paths, "TOPICS_MANIFEST", str(topics_manifest))
    monkeypatch.setattr(paths, "TOPICS", str(topics))
    calls = []
    original_scan = bootstrap.partition.scan

    def scan(*args, **kwargs):
        calls.append(kwargs)
        return original_scan(*args, **kwargs)

    monkeypatch.setattr(bootstrap.partition, "scan", scan)
    monkeypatch.setattr(
        bootstrap.signatures,
        "build",
        lambda *args: (_ for _ in ()).throw(AssertionError("separate build")),
    )

    class FakeBot:
        @classmethod
        def from_file(cls, *args, **kwargs):
            return cls()

    monkeypatch.setattr(bootstrap, "Bot", FakeBot)
    monkeypatch.setattr(
        bootstrap.topics,
        "create",
        lambda bot, manifest, path: ({}, []),
    )
    assert bootstrap.run(skip_export=True, split=True, size="2GiB", yes=True) == 0
    assert len(calls) == 1
    assert "signatures_out" in calls[0]
    saved = json.loads(sigs.read_text(encoding="utf-8"))
    assert "100" in saved


def test_run_builds_missing_signatures_without_rescanning_blocks(tmp_path, monkeypatch):
    _content_setup(tmp_path, monkeypatch)
    monkeypatch.setenv("CLONEGRAM_SOURCE_ID", "999")
    sigs = tmp_path / "signatures.json"
    topics_manifest = tmp_path / "topics.json"
    topics = tmp_path / "dest-topics.json"
    monkeypatch.setattr(paths, "SIGS", str(sigs))
    monkeypatch.setattr(paths, "TOPICS_MANIFEST", str(topics_manifest))
    monkeypatch.setattr(paths, "TOPICS", str(topics))
    builds = []
    monkeypatch.setattr(
        bootstrap.signatures,
        "build",
        lambda raw, out: builds.append((raw, out)) or 1,
    )
    monkeypatch.setattr(
        bootstrap.partition,
        "scan",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("unexpected scan")),
    )

    class FakeBot:
        @classmethod
        def from_file(cls, *args, **kwargs):
            return cls()

    monkeypatch.setattr(bootstrap, "Bot", FakeBot)
    monkeypatch.setattr(
        bootstrap.topics,
        "create",
        lambda bot, manifest, path: ({}, []),
    )
    assert bootstrap.run(skip_export=True) == 0
    assert builds == [(paths.RAW, paths.SIGS)]


def test_run_scans_without_callback_when_signatures_exist(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch, _messages(3 << 30))
    monkeypatch.setenv("CLONEGRAM_SOURCE_ID", "999")
    sigs = tmp_path / "signatures.json"
    sigs.write_text("{}", encoding="utf-8")
    topics_manifest = tmp_path / "topics-manifest.json"
    topics = tmp_path / "dest-topics.json"
    monkeypatch.setattr(paths, "BASE", str(tmp_path))
    monkeypatch.setattr(paths, "MANIFEST", str(tmp_path / "parts2-manifest.json"))
    monkeypatch.setattr(paths, "SIGS", str(sigs))
    monkeypatch.setattr(paths, "TOPICS_MANIFEST", str(topics_manifest))
    monkeypatch.setattr(paths, "TOPICS", str(topics))
    calls = []
    original_scan = bootstrap.partition.scan

    def scan(*args, **kwargs):
        calls.append(kwargs)
        return original_scan(*args, **kwargs)

    monkeypatch.setattr(bootstrap.partition, "scan", scan)
    monkeypatch.setattr(
        bootstrap.signatures,
        "build",
        lambda *args: (_ for _ in ()).throw(AssertionError("unexpected build")),
    )

    class FakeBot:
        @classmethod
        def from_file(cls, *args, **kwargs):
            return cls()

    monkeypatch.setattr(bootstrap, "Bot", FakeBot)
    monkeypatch.setattr(
        bootstrap.topics,
        "create",
        lambda bot, manifest, path: ({}, []),
    )
    assert bootstrap.run(skip_export=True, split=True, size="2GiB", yes=True) == 0
    assert len(calls) == 1
    assert "signatures_out" not in calls[0]


def test_run_force_rewrites_signatures_in_single_scan(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch, _messages(3 << 30))
    monkeypatch.setenv("CLONEGRAM_SOURCE_ID", "999")
    sigs = tmp_path / "signatures.json"
    sigs.write_text("{}", encoding="utf-8")
    manifest = tmp_path / "parts2-manifest.json"
    manifest.write_text("[]", encoding="utf-8")
    topics_manifest = tmp_path / "topics-manifest.json"
    topics = tmp_path / "dest-topics.json"
    monkeypatch.setattr(paths, "BASE", str(tmp_path))
    monkeypatch.setattr(paths, "MANIFEST", str(manifest))
    monkeypatch.setattr(paths, "SIGS", str(sigs))
    monkeypatch.setattr(paths, "TOPICS_MANIFEST", str(topics_manifest))
    monkeypatch.setattr(paths, "TOPICS", str(topics))
    monkeypatch.setattr(
        bootstrap,
        "_collect_source_topics",
        lambda source: [{"id": 100, "title": "T"}],
    )
    calls = []
    original_scan = bootstrap.partition.scan

    def scan(*args, **kwargs):
        calls.append(kwargs)
        return original_scan(*args, **kwargs)

    monkeypatch.setattr(bootstrap.partition, "scan", scan)
    monkeypatch.setattr(
        bootstrap.signatures,
        "build",
        lambda *args: (_ for _ in ()).throw(AssertionError("separate build")),
    )

    class FakeBot:
        @classmethod
        def from_file(cls, *args, **kwargs):
            return cls()

    monkeypatch.setattr(bootstrap, "Bot", FakeBot)
    monkeypatch.setattr(
        bootstrap.topics,
        "create",
        lambda bot, manifest, path: ({}, []),
    )
    assert (
        bootstrap.run(
            force=True,
            skip_export=True,
            split=True,
            size="2GiB",
            yes=True,
        )
        == 0
    )
    assert len(calls) == 1
    assert "signatures_out" in calls[0]
    saved = json.loads(sigs.read_text(encoding="utf-8"))
    assert "100" in saved


def test_run_explicit_split_with_missing_sigs_uses_single_scan(tmp_path, monkeypatch):
    _content_setup(tmp_path, monkeypatch)
    monkeypatch.setenv("CLONEGRAM_SOURCE_ID", "999")
    sigs = tmp_path / "signatures.json"
    topics_manifest = tmp_path / "topics-manifest.json"
    topics = tmp_path / "dest-topics.json"
    monkeypatch.setattr(paths, "SIGS", str(sigs))
    monkeypatch.setattr(paths, "TOPICS_MANIFEST", str(topics_manifest))
    monkeypatch.setattr(paths, "TOPICS", str(topics))
    calls = []
    original_scan = bootstrap.partition.scan

    def scan(*args, **kwargs):
        calls.append(kwargs)
        return original_scan(*args, **kwargs)

    monkeypatch.setattr(bootstrap.partition, "scan", scan)
    monkeypatch.setattr(
        bootstrap.signatures,
        "build",
        lambda *args: (_ for _ in ()).throw(AssertionError("separate build")),
    )

    class FakeBot:
        @classmethod
        def from_file(cls, *args, **kwargs):
            return cls()

    monkeypatch.setattr(bootstrap, "Bot", FakeBot)
    monkeypatch.setattr(
        bootstrap.topics,
        "create",
        lambda bot, manifest, path: ({}, []),
    )
    assert (
        bootstrap.run(
            skip_export=True,
            split=True,
            size="1GiB",
            yes=True,
        )
        == 0
    )
    assert len(calls) == 1
    assert "signatures_out" in calls[0]
    assert sigs.exists()


def test_content_manifest_does_not_preserve_stale_done(tmp_path, monkeypatch):
    _content_setup(tmp_path, monkeypatch)
    manifest_path = Path(paths.MANIFEST)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest[0]["sha256"] = "new"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    state_path = tmp_path / "state.json"
    state_data = json.loads(state_path.read_text(encoding="utf-8"))
    state_data["100:001.json"]["sha256"] = "old"
    state_path.write_text(json.dumps(state_data), encoding="utf-8")
    titles = {100: "T"}
    topics_map, _, _ = bootstrap.partition.scan(paths.RAW, titles)
    old_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    old_state = json.loads(state_path.read_text(encoding="utf-8"))
    _parts, _payloads, keys, preserved, new_blocks = bootstrap._content_manifest(
        topics_map, titles, 999, 1 << 30, old_manifest, old_state
    )
    assert preserved == 0
    assert keys == set()
    assert new_blocks >= 1


def test_content_plan_rejects_invalid_done_payload(tmp_path, monkeypatch):
    _content_setup(tmp_path, monkeypatch)
    (tmp_path / "parts2" / "100" / "001.json").write_text("[]", encoding="utf-8")
    with pytest.raises(SystemExit) as exc:
        bootstrap.plan("1GiB", content_aware=True)
    assert "done block payload" in str(exc.value)


def test_content_run_preserves_done_and_writes_new_parts(tmp_path, monkeypatch):
    _content_setup(tmp_path, monkeypatch)
    monkeypatch.setenv("CLONEGRAM_SOURCE_ID", "999")
    monkeypatch.setattr(paths, "TOPICS_MANIFEST", str(tmp_path / "topics.json"))
    monkeypatch.setattr(paths, "TOPICS", str(tmp_path / "dest-topics.json"))
    sigs = tmp_path / "signatures.json"
    sigs.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(paths, "SIGS", str(sigs))

    class FakeBot:
        @classmethod
        def from_file(cls, *args, **kwargs):
            return cls()

    calls = []
    monkeypatch.setattr(bootstrap, "Bot", FakeBot)
    monkeypatch.setattr(
        bootstrap.topics,
        "create",
        lambda bot, manifest, path: calls.append(manifest) or ({}, []),
    )
    assert (
        bootstrap.run(
            skip_export=True,
            split=True,
            size="1GiB",
            yes=True,
            content_aware=True,
        )
        == 0
    )
    manifest = json.loads(open(paths.MANIFEST, encoding="utf-8").read())
    assert [(p["sid"], p["name"]) for p in manifest] == [
        (100, "001.json"),
        (100, "003.json"),
    ]
    state = json.loads((tmp_path / "state.json").read_text())
    assert list(state) == ["100:001.json"]
    assert (tmp_path / "parts2" / "100" / "003.json").exists()
    assert calls


def test_prompt_split_accepts_only_english(monkeypatch):
    for answer, expected in (
        ("", True),
        ("y", True),
        ("YeS", True),
        ("n", False),
        ("NO", False),
    ):
        monkeypatch.setattr("builtins.input", lambda _p, answer=answer: answer)
        assert bootstrap._prompt_split() is expected
    for answer in ("s", "sim", "não", "nao", "maybe"):
        monkeypatch.setattr("builtins.input", lambda _p, answer=answer: answer)
        with pytest.raises(SystemExit) as exc:
            bootstrap._prompt_split()
        assert "invalid answer; use y/yes or n/no" in str(exc.value)
