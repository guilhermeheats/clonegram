import json
import os
from types import SimpleNamespace

from clonegram import deep
from clonegram.deep import select

A = ("a", "", 10)
B = ("b", "", 30)
P = ("photo", "", 0)
BIG = ("big", "", 100)


def test_select_documents_only_and_max():
    expected = [(A, 1), (P, 2), (BIG, 3)]
    found = [(A, 10), (P, 20), (BIG, 30)]
    assert select(expected, found, max_bytes=50, limit=5) == [(1, 10, 10)]


def test_select_limit_and_order():
    expected = [(A, 1), (B, 2)]
    found = [(A, 10), (B, 20)]
    assert select(expected, found, max_bytes=100, limit=1) == [(2, 20, 30)]
    assert select(expected, found, max_bytes=100, limit=1, all_=True) == [
        (2, 20, 30),
        (1, 10, 10),
    ]


def test_select_ignores_unmatched():
    expected = [(A, 1)]
    found = []
    assert select(expected, found, max_bytes=100, limit=5) == []


def _wire_run(monkeypatch, tmp_path, download):
    monkeypatch.setattr(deep.config, "require", lambda name, value: "1")
    monkeypatch.setattr(deep.paths, "BASE", str(tmp_path))
    monkeypatch.setattr(
        deep.verify,
        "collect",
        lambda sid: {
            "pending": 0,
            "expected": [(("a", "", 5), 1)],
            "found": [(("a", "", 5), 10)],
        },
    )
    monkeypatch.setattr(deep.tdl, "download", download)


def test_deep_run_prints_english_summary_and_ok_status(tmp_path, monkeypatch, capsys):
    def download(url, directory):
        os.makedirs(directory, exist_ok=True)
        with open(os.path.join(directory, "f.bin"), "wb") as fh:
            fh.write(b"hello")
        return SimpleNamespace(returncode=0)

    _wire_run(monkeypatch, tmp_path, download)
    assert deep.run(1, max_mb=1, limit=5) == 0
    out = capsys.readouterr().out
    assert "files=1" in out
    assert "summary: ok=1 different=0 errors=0 report=" in out
    report = json.loads((tmp_path / "deep-verify-1.json").read_text())
    assert report[0]["status"] == "ok"


def test_deep_run_prints_error_status(tmp_path, monkeypatch, capsys):
    _wire_run(
        monkeypatch,
        tmp_path,
        lambda url, directory: SimpleNamespace(returncode=1),
    )
    assert deep.run(1, max_mb=1, limit=5) == 2
    out = capsys.readouterr().out
    assert "summary: ok=0 different=0 errors=1 report=" in out
    report = json.loads((tmp_path / "deep-verify-1.json").read_text())
    assert report[0]["status"] == "error"


def test_deep_run_prints_different_status(tmp_path, monkeypatch, capsys):
    def download(url, directory):
        os.makedirs(directory, exist_ok=True)
        name = "dst" if url.endswith("/10") else "src"
        with open(os.path.join(directory, f"{name}.bin"), "wb") as fh:
            fh.write(b"hello" if name == "src" else b"hell")
        return SimpleNamespace(returncode=0)

    _wire_run(monkeypatch, tmp_path, download)
    assert deep.run(1, max_mb=1, limit=5) == 2
    out = capsys.readouterr().out
    assert "summary: ok=0 different=1 errors=0 report=" in out
    report = json.loads((tmp_path / "deep-verify-1.json").read_text())
    assert report[0]["status"] == "different"
