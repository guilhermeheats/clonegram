import gzip
import os

from clonegram import logview


def test_clean_line_strips_ansi_and_classifies_severity():
    assert logview.clean_line("\x1b[31mERROR\x1b[0m failed\n") == "ERROR failed"
    assert (
        logview.clean_line(
            "\x1b]0;title\x07A\x1bPpayload\x1b\\B\x9b31mC\x1bD\x00\tok\n"
        )
        == "ABCD\tok"
    )
    assert logview.severity("ERROR failed") == "error"
    assert logview.severity("block failed") == "error"
    assert logview.severity("timeout waiting") == "error"
    assert logview.severity("auth lost") == "error"
    assert logview.severity("AUTH_KEY_UNREGISTERED") == "error"
    assert logview.severity("SKIP topic") == "warn"
    assert logview.severity("retry 2") == "warn"
    assert logview.severity("INFO ready") == "info"


def test_read_lines_normalizes_cr_and_filters(tmp_path):
    path = tmp_path / "run.log"
    raw = "\x1b[32mINFO\x1b[0m ready\rERROR auth timeout\nWARN SKIP retry\nplain\r\n"
    path.write_text(raw, encoding="utf-8")
    assert logview.read_lines(path) == [
        "INFO ready",
        "ERROR auth timeout",
        "WARN SKIP retry",
        "plain",
    ]
    assert logview.read_lines(path, limit=2) == ["WARN SKIP retry", "plain"]
    assert logview.read_lines(path, grep="error") == ["ERROR auth timeout"]
    assert logview.read_lines(path, level="warn") == [
        "ERROR auth timeout",
        "WARN SKIP retry",
    ]
    assert logview.read_lines(path, level="error", grep="timeout") == [
        "ERROR auth timeout"
    ]
    assert path.read_bytes().decode("utf-8") == raw


def test_read_lines_crlf_across_chunks(tmp_path):
    path = tmp_path / "run.log"
    path.write_bytes(b"A" * 65535 + b"\r\nB\r\n")
    lines = logview.read_lines(path)
    assert lines == ["A" * 65535, "B"]


def test_find_log_prefers_primary_and_latest(tmp_path):
    primary = tmp_path / "forward-run.log"
    log_dir = tmp_path / "forward-logs"
    log_dir.mkdir()
    assert logview.find_log(str(primary), str(log_dir)) is None
    old = log_dir / "1-1.log"
    new = log_dir / "2-1.log"
    old.write_text("old\n", encoding="utf-8")
    new.write_text("new\n", encoding="utf-8")
    os.utime(old, (1, 1))
    os.utime(new, (2, 2))
    assert logview.find_log(str(primary), str(log_dir)) == str(new)
    primary.write_text("main\n", encoding="utf-8")
    assert logview.find_log(str(primary), str(log_dir)) == str(primary)


def test_read_lines_and_find_log_support_gzip_logs(tmp_path):
    log_dir = tmp_path / "forward-logs"
    log_dir.mkdir()
    primary = tmp_path / "forward-run.log"
    old = log_dir / "1-1.log"
    new = log_dir / "2-1.log.gz"
    old.write_text("old\n", encoding="utf-8")
    raw = "\x1b[32mINFO\x1b[0m ready\rERROR auth timeout\nWARN SKIP retry\n"
    with gzip.open(new, "wb") as handle:
        handle.write(raw.encode("utf-8"))
    os.utime(old, (100, 100))
    os.utime(new, (200, 200))
    assert logview.find_log(str(primary), str(log_dir)) == str(new)
    assert logview.read_lines(new) == [
        "INFO ready",
        "ERROR auth timeout",
        "WARN SKIP retry",
    ]
    assert logview.read_lines(new, limit=1) == ["WARN SKIP retry"]
    assert logview.read_lines(new, grep="auth") == ["ERROR auth timeout"]
    assert logview.read_lines(new, level="error") == ["ERROR auth timeout"]
    primary.write_text("main\n", encoding="utf-8")
    assert logview.find_log(str(primary), str(log_dir)) == str(primary)


def test_find_log_tie_prefers_plain_log_and_tail_text_reads_gzip(tmp_path):
    log_dir = tmp_path / "forward-logs"
    log_dir.mkdir()
    plain = log_dir / "1-1.log"
    compressed = log_dir / "1-1.log.gz"
    plain.write_text("plain\n", encoding="utf-8")
    with gzip.open(compressed, "wb") as handle:
        handle.write(b"line1\nlast line\n")
    os.utime(plain, (50, 50))
    os.utime(compressed, (50, 50))
    assert logview.find_log(str(tmp_path / "missing.log"), str(log_dir)) == str(plain)
    assert logview.tail_text(str(compressed), 10) == "last line\n"
    assert "last line" in logview.tail_text(str(compressed), 4096)


def test_find_log_ignores_symlinks_dangling_and_fifo(tmp_path):
    log_dir = tmp_path / "forward-logs"
    log_dir.mkdir()
    outside = tmp_path / "outside.log"
    outside.write_text("external secret\n", encoding="utf-8")
    os.utime(outside, (300, 300))
    os.symlink(outside, log_dir / "evil.log")
    os.symlink(log_dir / "missing-target.log", log_dir / "dangling.log")
    os.mkfifo(log_dir / "pipe.log")
    good = log_dir / "good.log"
    good.write_text("good\n", encoding="utf-8")
    os.utime(good, (100, 100))
    assert logview.find_log(str(tmp_path / "missing.log"), str(log_dir)) == str(good)


def test_corrupted_gzip_is_handled_without_traceback(tmp_path):
    bad = tmp_path / "bad.log.gz"
    bad.write_bytes(b"not a gzip file")
    assert logview.read_lines(bad) == []
    assert logview.tail_text(str(bad), 1024) == ""


def test_tail_helpers_return_empty_for_missing_or_symlink(tmp_path):
    missing = tmp_path / "missing.log"
    assert logview.tail_lines(str(missing), 10) == []
    assert logview.tail_text(str(missing), 100) == ""
    outside = tmp_path / "outside.log"
    outside.write_text("external\n", encoding="utf-8")
    link = tmp_path / "link.log"
    os.symlink(outside, link)
    assert logview.tail_lines(str(link), 10) == []
    assert logview.tail_text(str(link), 100) == ""


def test_log_follower_reads_appends_and_truncation(tmp_path):
    path = tmp_path / "run.log"
    path.write_text("old\n", encoding="utf-8")
    follower = logview.LogFollower(str(path))
    try:
        assert follower.poll() == []
        with open(path, "a", encoding="utf-8") as handle:
            handle.write("new \x1b[31mERROR\x1b[0m\npartial")
        assert follower.poll() == ["new ERROR"]
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(" end\n")
        assert follower.poll() == ["partial end"]
        path.write_text("after\rnext\n", encoding="utf-8")
        assert follower.poll() == ["after", "next"]
    finally:
        follower.close()


def test_log_follower_crlf_across_polls(tmp_path):
    path = tmp_path / "run.log"
    path.write_bytes(b"")
    follower = logview.LogFollower(str(path))
    try:
        assert follower.poll() == []
        with open(path, "ab") as handle:
            handle.write(b"line\r")
        assert follower.poll() == []
        with open(path, "ab") as handle:
            handle.write(b"\nnext\n")
        assert follower.poll() == ["line", "next"]
    finally:
        follower.close()


def test_log_follower_detects_truncation_and_regrowth(tmp_path):
    path = tmp_path / "run.log"
    path.write_text("A" * 100 + "\n", encoding="utf-8")
    follower = logview.LogFollower(str(path))
    try:
        assert follower.poll() == []
        path.write_text("B" * 200 + "\n", encoding="utf-8")
        assert follower.poll() == ["B" * 200]
    finally:
        follower.close()


def test_read_lines_snapshot_and_follower_offset(tmp_path):
    path = tmp_path / "run.log"
    path.write_text("old1\nold2\n", encoding="utf-8")
    follower = logview.LogFollower(str(path))
    try:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write("new\n")
        assert logview.read_lines(path, max_bytes=follower.offset) == [
            "old1",
            "old2",
        ]
        assert follower.poll() == ["new"]
    finally:
        follower.close()


def test_log_follower_reopens_replaced_file(tmp_path):
    path = tmp_path / "run.log"
    path.write_text("old\n", encoding="utf-8")
    follower = logview.LogFollower(str(path))
    try:
        assert follower.poll() == []
        rotated = tmp_path / "run.log.new"
        rotated.write_text("rotated line\n", encoding="utf-8")
        os.replace(rotated, path)
        assert follower.poll() == ["rotated line"]
    finally:
        follower.close()
