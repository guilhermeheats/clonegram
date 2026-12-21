import json

from clonegram import paths, verify


def test_report_ok():
    data = {
        "pending": 0,
        "expected": [(("a", "", 1), 1)],
        "found": [(("a", "", 1), 10)],
        "missing": [],
        "extra": [],
        "unknown": 0,
    }
    assert verify.report(data) == 0


def test_report_missing():
    data = {
        "pending": 0,
        "expected": [(("a", "", 1), 1)],
        "found": [],
        "missing": [1],
        "extra": [],
        "unknown": 0,
    }
    assert verify.report(data) == 2


def test_report_pending():
    assert verify.report({"pending": 2}) == 3


def test_collect_marks_stale_done_as_pending(tmp_path, monkeypatch):
    manifest = tmp_path / "parts2-manifest.json"
    manifest.write_text(
        json.dumps(
            [
                {
                    "sid": 1,
                    "part": 1,
                    "name": "001.json",
                    "count": 1,
                    "bytes": 10,
                    "sha256": "new",
                }
            ]
        ),
        encoding="utf-8",
    )
    sigs = tmp_path / "signatures.json"
    sigs.write_text("{}", encoding="utf-8")
    topics = tmp_path / "dest-topics.json"
    topics.write_text('{"1": {"thread_id": 7}}', encoding="utf-8")
    state = tmp_path / "forward-state.json"
    state.write_text(
        json.dumps(
            {
                "1:001.json": {
                    "status": "done",
                    "count": 1,
                    "bytes": 10,
                    "sha256": "old",
                }
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(paths, "SIGS", str(sigs))
    monkeypatch.setattr(paths, "MANIFEST", str(manifest))
    monkeypatch.setattr(paths, "TOPICS", str(topics))
    monkeypatch.setattr(paths, "STATE", str(state))
    data = verify.collect(1)
    assert data["pending"] == 1
    assert data["expected"] == []
