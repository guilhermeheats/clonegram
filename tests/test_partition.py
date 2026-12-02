import json

from tgclone.partition import (
    add_max_bytes,
    is_filler,
    media_size,
    scan,
    topics_manifest,
    write_parts,
)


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
