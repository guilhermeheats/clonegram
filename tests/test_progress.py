import os

from clonegram import progress

ANSI_LINE = (
    "\x1b[34m💻 𝗗𝗘𝗩(1):2 -> [c~ ...\x1b[0m \x1b[91m80.0%\x1b[0m"
    "\x1b[33m [######..]\x1b[0m\x1b[90m [\x1b[36m480.16 MB\x1b[0m"
    "\x1b[90m in \x1b[32m14m18.235s\x1b[0m\x1b[90m; ~ETA: "
    "\x1b[32m3m48s\x1b[0m\x1b[90m; \x1b[35m572.90 KB/s\x1b[0m\x1b[90m]\x1b[0m"
)


def test_parse_tdl_progress_strips_ansi_and_extracts_fields():
    parsed = progress.parse_tdl_progress(ANSI_LINE)
    assert parsed == {
        "percent": 80.0,
        "eta": "3m48s",
        "speed": "572.90 KB/s",
        "bytes": "480.16 MB",
        "elapsed": "14m18.235s",
    }


def test_parse_tdl_progress_uses_last_line():
    text = "\n".join(
        [
            ANSI_LINE,
            "\x1b[91m 0.0%\x1b[0m [........] [0 in 36ms; 0/s]",
            "\x1b[91m12.5%\x1b[0m [##......] [50 MB in 1m; ~ETA: 7m; 500 KB/s]",
        ]
    )
    parsed = progress.parse_tdl_progress(text)
    assert parsed["percent"] == 12.5
    assert parsed["eta"] == "7m"
    assert parsed["bytes"] == "50 MB"


def test_parse_tdl_progress_invalid_or_empty():
    assert progress.parse_tdl_progress("") is None
    assert progress.parse_tdl_progress("sem progresso\n") is None
    assert progress.parse_tdl_progress("\x1b[91mabc%\x1b[0m") is None


def test_read_block_progress_reads_tail(tmp_path):
    path = tmp_path / "11697-21.log"
    prefix = "antigo 10.0% [..]\n" * 200
    path.write_text(prefix + ANSI_LINE + "\n", encoding="utf-8")
    assert len(prefix) > 512
    parsed = progress.read_block_progress(str(path), tail_bytes=512)
    assert parsed["percent"] == 80.0
    assert progress.read_block_progress(str(tmp_path / "missing")) is None


def test_parse_tdl_progress_zero_item_and_carriage_returns():
    zero = "\x1b[91m 0.0%\x1b[0m [........] [0 in 36ms; 0/s]"
    parsed = progress.parse_tdl_progress(zero)
    assert parsed["percent"] == 0.0
    assert parsed["bytes"] == "0"
    assert parsed["elapsed"] == "36ms"
    assert parsed["speed"] == "0/s"
    assert parsed["eta"] == ""

    text = "10.0% [..] [10 MB in 1s; ~ETA: 9s; 10 KB/s]\r" + zero
    parsed = progress.parse_tdl_progress(text)
    assert parsed["percent"] == 0.0
    assert parsed["speed"] == "0/s"

    text = zero + "\r\n" + ANSI_LINE
    assert progress.parse_tdl_progress(text)["percent"] == 80.0


def test_parse_tdl_progress_ignores_filename_fields():
    line = (
        "file 100 MB/s [50 MB in 1m] 80.0% [######..] "
        "[480.16 MB in 14m18s; ~ETA: 3m48s; 572.90 KB/s]"
    )
    parsed = progress.parse_tdl_progress(line)
    assert parsed["speed"] == "572.90 KB/s"
    assert parsed["bytes"] == "480.16 MB"
    assert parsed["elapsed"] == "14m18s"
    assert parsed["eta"] == "3m48s"


def _line(percent):
    return (
        f"{percent:.1f}% [######..] [480.16 MB in 14m18s; ~ETA: 3m48s; 572.90 KB/s]\n"
    )


def _done_line():
    return "done! [480.16 MB in 14m18s; 572.90 KB/s]\n"


def test_read_block_progress_aggregates_done_items(tmp_path):
    progress.clear_cache()
    path = tmp_path / "11697-21.log"
    path.write_text(
        _line(0.0) + _done_line() + _line(50.0),
        encoding="utf-8",
    )
    parsed = progress.read_block_progress(str(path), total_items=3)
    assert parsed["items_done"] == 1
    assert parsed["items_total"] == 3
    assert parsed["current_item"] == 2
    assert parsed["percent"] == 50.0
    assert parsed["overall_percent"] == 50.0

    with open(path, "a", encoding="utf-8") as f:
        f.write(_done_line() + _line(25.0))
    parsed = progress.read_block_progress(str(path), total_items=3)
    assert parsed["items_done"] == 2
    assert parsed["current_item"] == 3
    assert parsed["overall_percent"] == 75.0

    path.write_text(_line(10.0), encoding="utf-8")
    parsed = progress.read_block_progress(str(path), total_items=3)
    assert parsed["items_done"] == 0
    assert parsed["percent"] == 10.0
    assert parsed["current_item"] == 1
    assert parsed["overall_percent"] == 3.3


def test_read_block_progress_detects_truncate_regrowth(tmp_path):
    progress.clear_cache()
    path = tmp_path / "11697-21.log"
    first = _done_line() * 4 + _line(50.0)
    path.write_text(first, encoding="utf-8")
    offset = len(first.encode("utf-8"))
    parsed = progress.read_block_progress(str(path), total_items=5)
    assert parsed["items_done"] == 4

    second = _done_line() + _line(10.0)
    second += "x" * max(0, offset - len(second.encode("utf-8")) + 100)
    path.write_text(second, encoding="utf-8")
    assert len(second.encode("utf-8")) > offset
    parsed = progress.read_block_progress(str(path), total_items=5)
    assert parsed["items_done"] == 1


def test_read_block_progress_clears_missing_cache_and_inode(tmp_path):
    progress.clear_cache()
    path = tmp_path / "11697-21.log"
    path.write_text(_line(10.0) + _done_line(), encoding="utf-8")
    assert progress.read_block_progress(str(path), total_items=2)["items_done"] == 1
    absolute = os.path.abspath(str(path))
    assert absolute in progress._STATE
    path.unlink()
    assert progress.read_block_progress(str(path)) is None
    assert absolute not in progress._STATE

    path.write_text(_line(10.0) + _done_line() * 2, encoding="utf-8")
    assert progress.read_block_progress(str(path), total_items=3)["items_done"] == 2
    replacement = tmp_path / "new.log"
    replacement.write_text(_line(20.0), encoding="utf-8")
    os.replace(replacement, path)
    parsed = progress.read_block_progress(str(path), total_items=3)
    assert parsed["items_done"] == 0
    assert parsed["percent"] == 20.0


def test_read_block_progress_clamps_overcount_and_invalid_total(tmp_path):
    progress.clear_cache()
    path = tmp_path / "11697-21.log"
    path.write_text(_done_line() * 4 + _line(40.0), encoding="utf-8")
    parsed = progress.read_block_progress(str(path), total_items=2)
    assert parsed["items_done"] == 2
    assert parsed["current_item"] == 2
    assert parsed["overall_percent"] == 100.0
    for bad in (0, -1, True, "3", None):
        parsed = progress.read_block_progress(str(path), total_items=bad)
        assert parsed["items_total"] is None
        assert parsed["overall_percent"] is None
        assert parsed["current_item"] is None


def test_read_block_progress_ignores_non_progress_done_text(tmp_path):
    progress.clear_cache()
    path = tmp_path / "11697-21.log"
    path.write_text(
        "erro 99% done! no file\n" + _line(30.0) + _done_line(),
        encoding="utf-8",
    )
    parsed = progress.read_block_progress(str(path), total_items=2)
    assert parsed["items_done"] == 1


def test_read_block_progress_chunk_boundary(tmp_path, monkeypatch):
    progress.clear_cache()
    monkeypatch.setattr(progress, "SCAN_CHUNK", 17)
    path = tmp_path / "11697-21.log"
    path.write_text(_line(10.0) + _done_line() + _line(20.0), encoding="utf-8")
    parsed = progress.read_block_progress(str(path), total_items=2)
    assert parsed["items_done"] == 1


def test_read_block_progress_counts_colored_cr_and_unterminated_done_lines(
    tmp_path,
):
    progress.clear_cache()
    colored_done = (
        "\x1b[34m💻 𝗗𝗘𝗩(1):2 -> [c~ ...\x1b[0m done! "
        "\x1b[90m[\x1b[36m635.08 MB\x1b[0m\x1b[90m in \x1b[32m32m15.7s\x1b[0m"
        "\x1b[90m; \x1b[35m335.94 KB/s\x1b[0m\x1b[90m]\x1b[0m"
    )
    path = tmp_path / "11697-21.log"
    path.write_text(_line(10.0) + colored_done + "\r", encoding="utf-8")
    parsed = progress.read_block_progress(str(path), total_items=4)
    assert parsed["items_done"] == 1

    done = _done_line().strip()
    with open(path, "a", encoding="utf-8") as f:
        f.write(done + "\r" + done + "\r\n" + _line(20.0))
    parsed = progress.read_block_progress(str(path), total_items=4)
    assert parsed["items_done"] == 3

    with open(path, "a", encoding="utf-8") as f:
        f.write(done)
    parsed = progress.read_block_progress(str(path), total_items=4)
    assert parsed["items_done"] == 4
    parsed = progress.read_block_progress(str(path), total_items=4)
    assert parsed["items_done"] == 4


def test_read_block_progress_without_total_items(tmp_path):
    progress.clear_cache()
    path = tmp_path / "11697-21.log"
    path.write_text(_line(80.0), encoding="utf-8")
    parsed = progress.read_block_progress(str(path))
    assert parsed["overall_percent"] is None
    assert parsed["items_total"] is None
    assert parsed["current_item"] is None


def test_progress_bar():
    assert progress.bar(0, 10) == "[----------]"
    assert progress.bar(50, 10) == "[#####-----]"
    assert progress.bar(100, 10) == "[##########]"
    assert progress.bar(150, 10) == "[##########]"
    assert progress.bar(None, 4) == "[----]"
