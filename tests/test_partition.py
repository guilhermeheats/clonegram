import io
import json

import pytest

from clonegram.partition import (
    add_max_bytes,
    build_parts,
    is_filler,
    iter_messages,
    load_units_index,
    media_size,
    plan_from_units,
    save_units_index,
    scan,
    topics_manifest,
    units_index,
    write_parts,
)
from clonegram.signatures import signature


def test_is_filler():
    assert is_filler("\u3164\u200b")
    assert not is_filler("oi")


def test_media_size_photo_uses_largest_size():
    media = {"Photo": {"Sizes": [{"Size": 10}, {"Size": 20}, {"Size": None}]}}
    assert media_size(media) == 20


def test_media_size_document():
    assert media_size({"Document": {"Size": 42}}) == 42
    assert media_size(None) == 0


def test_scan(tmp_path):
    raw = {
        "messages": [
            {
                "id": 100,
                "raw": {"Message": "root", "Media": {"Document": {"Size": 10}}},
            },
            {
                "id": 101,
                "raw": {
                    "Message": "reply",
                    "ReplyTo": {"ReplyToMsgID": 100},
                    "Media": {"Document": {"Size": 5}},
                },
            },
            {"id": 102, "raw": {"Message": "general"}},
            {
                "id": 103,
                "raw": {
                    "Message": "x" * 1025,
                    "Media": {"Document": {"Size": 2}},
                },
            },
            {"id": 104, "raw": {"Message": "\u3164"}},
        ]
    }
    src = tmp_path / "raw.json"
    src.write_text(json.dumps(raw), encoding="utf-8")
    topics, long_, filler_ = scan(str(src), {100: "T"})
    assert topics[100] == [(100, 10, None), (101, 5, None)]
    assert topics[1] == [(102, 0, None)]
    assert [x["id"] for x in long_] == [103]
    assert [x["id"] for x in filler_] == [104]


def test_write_parts_and_max_bytes(tmp_path):
    topics = {100: [(1, 10, None), (2, 5, None)], 200: [(3, 0, None)]}
    titles = {100: "A", 200: "B"}
    manifest = write_parts(str(tmp_path), topics, titles, 999, max_msgs=100)
    assert len(manifest) == 2
    assert manifest[0]["bytes"] == 15
    with open(manifest[0]["path"], encoding="utf-8") as f:
        assert json.load(f)["id"] == 999

    sigs = {"1": ["", "", 10], "2": ["", "", 5], "3": ["", "", 0]}
    manifest = add_max_bytes(manifest, sigs)
    assert [p["max_bytes"] for p in manifest] == [10, 0]

    manifest = write_parts(str(tmp_path), topics, titles, 999, max_msgs=100)
    sizes = {"1": 10, "2": 5, "3": 0}
    manifest = add_max_bytes(manifest, sizes)
    assert [p["max_bytes"] for p in manifest] == [10, 0]


def test_topics_manifest():
    manifest = [
        {"sid": 100, "part": 1, "count": 2, "title": "A"},
        {"sid": 100, "part": 2, "count": 3, "title": "A"},
        {"sid": 200, "part": 1, "count": 1, "title": "B"},
    ]
    data = topics_manifest(manifest)
    assert data["topics"] == [
        {"source_topic": 100, "title": "A", "count": 5},
        {"source_topic": 200, "title": "B", "count": 1},
    ]


def test_iter_messages_small_chunks_and_escapes():
    payload = {
        "about": "x",
        "messages": [
            {"id": 1, "raw": {"Message": 'a " } { \\\\ b'}},
            {"id": 2, "raw": {"Message": "çã"}},
        ],
    }
    text = json.dumps(payload, ensure_ascii=False)
    for chunk in (1, 3, 7, 1024):
        got = list(iter_messages(io.StringIO(text), chunk_size=chunk))
        assert [msg["id"] for msg in got] == [1, 2]


def test_iter_messages_rejects_truncated_or_bad_items():
    for text in (
        '{"messages": [{"id": 1}',
        '{"messages": []',
        '{"messages": [1]}',
    ):
        with pytest.raises(ValueError):
            list(iter_messages(io.StringIO(text)))


def test_scan_collects_signatures_in_same_pass(tmp_path):
    raw = {
        "messages": [
            {"id": 1, "raw": {"Message": "a"}},
            {
                "id": 2,
                "raw": {
                    "Message": "b",
                    "Media": {"Document": {"Size": 5, "FileName": "f"}},
                },
            },
            {
                "id": 3,
                "raw": {
                    "Message": "x" * 1025,
                    "Media": {"Document": {"Size": 7, "FileName": "long"}},
                },
            },
            {"id": 4, "raw": {"Message": "\u3164"}},
        ]
    }
    src = tmp_path / "raw.json"
    src.write_text(json.dumps(raw), encoding="utf-8")
    sigs = {}
    topics, long_, filler = scan(
        str(src),
        {1: "T"},
        signatures_out=sigs,
        signature_fn=signature,
    )
    assert topics[1]
    assert len(long_) == 1
    assert len(filler) == 1
    assert sigs == {
        "1": ("a", "", 0),
        "2": ("b", "f", 5),
        "3": ("x" * 1025, "long", 7),
        "4": ("\u3164", "", 0),
    }


def test_scan_requires_signature_callback_pair(tmp_path):
    src = tmp_path / "raw.json"
    src.write_text('{"messages": []}', encoding="utf-8")
    with pytest.raises(ValueError):
        scan(str(src), {}, signatures_out={})
    with pytest.raises(ValueError):
        scan(str(src), {}, signature_fn=signature)


def test_units_index_roundtrip_and_invalidation(tmp_path):
    raw = tmp_path / "raw.json"
    raw.write_text("{}", encoding="utf-8")
    topics = {100: [(1, 10, None), (2, 5, None), (3, 5, "g"), (4, 5, "g")]}
    expected = {"100": [[None, 10, 1], [None, 5, 1], ["g", 10, 2]]}
    assert units_index(topics) == expected

    path = tmp_path / "units.json"
    save_units_index(str(path), str(raw), topics)
    assert load_units_index(str(path), str(raw)) == expected

    raw.write_text("{} ", encoding="utf-8")
    assert load_units_index(str(path), str(raw)) is None


def test_build_parts_matches_plan_from_units(tmp_path):
    topics = {100: [(1, 6, None), (2, 6, "g"), (3, 6, "g"), (4, 3, None)]}
    titles = {100: "T"}
    parts, payloads = build_parts(topics, titles, 999, max_msgs=10**9, max_bytes=10)
    assert len(parts) == len(payloads)
    assert [p["bytes"] for p in parts] == [6, 12, 3]
    assert [p["max_bytes"] for p in parts] == [6, 6, 3]
    assert parts[0]["sha256"]

    plan = plan_from_units(units_index(topics), 10)
    assert plan[100] == [(p["bytes"], p["count"]) for p in parts]
