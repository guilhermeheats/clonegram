import json

from clonegram.signatures import build, doc_name, signature


def test_text_message():
    assert signature({}) == ("", "", 0)
    assert signature({"Message": "oi"}) == ("oi", "", 0)


def test_photo_has_no_name_or_size():
    raw = {"Message": "cap", "Media": {"Photo": {"Sizes": [{"Size": 999}]}}}
    assert signature(raw) == ("cap", "", 0)


def test_document_uses_attribute_filename():
    raw = {
        "Message": "cap",
        "Media": {"Document": {"Size": 123, "Attributes": [{"FileName": "a.mp4"}]}},
    }
    assert signature(raw) == ("cap", "a.mp4", 123)


def test_document_filename_field_wins():
    raw = {"Media": {"Document": {"Size": 1, "FileName": "x.bin"}}}
    assert signature(raw) == ("", "x.bin", 1)


def test_doc_name_empty():
    assert doc_name({}) == ""


def test_build(tmp_path):
    raw = {
        "messages": [
            {"id": 1, "raw": {"Message": "a"}},
            {
                "id": 2,
                "raw": {
                    "Media": {
                        "Document": {
                            "Size": 5,
                            "Attributes": [{"FileName": "f"}],
                        }
                    }
                },
            },
        ]
    }
    src = tmp_path / "raw.json"
    src.write_text(json.dumps(raw), encoding="utf-8")
    out = tmp_path / "sig.json"
    assert build(str(src), str(out)) == 2
    assert json.loads(out.read_text()) == {"1": ["a", "", 0], "2": ["", "f", 5]}


def test_build_streams_through_iter_messages(tmp_path, monkeypatch):
    calls = []

    def fake_iter_messages(handle):
        calls.append(handle)
        yield {"id": 1, "raw": {"Message": "a"}}

    monkeypatch.setattr("clonegram.signatures.iter_messages", fake_iter_messages)
    src = tmp_path / "raw.json"
    src.write_text("{}", encoding="utf-8")
    out = tmp_path / "sig.json"
    assert build(str(src), str(out)) == 1
    assert calls
    assert json.loads(out.read_text()) == {"1": ["a", "", 0]}
