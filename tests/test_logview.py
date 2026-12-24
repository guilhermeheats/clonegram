import os

from clonegram import logview


def test_clean_line_strips_ansi_and_classifies_severity():
    assert logview.clean_line("\x1b[31mERROR\x1b[0m failed\n") == "ERROR failed"
    assert logview.severity("ERROR failed") == "error"
    assert logview.severity("block failed") == "error"
    assert logview.severity("timeout waiting") == "error"
    assert logview.severity("auth perdida") == "error"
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
