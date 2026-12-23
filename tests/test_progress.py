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


def test_progress_bar():
    assert progress.bar(0, 10) == "[----------]"
    assert progress.bar(50, 10) == "[#####-----]"
    assert progress.bar(100, 10) == "[##########]"
    assert progress.bar(150, 10) == "[##########]"
    assert progress.bar(None, 4) == "[----]"
