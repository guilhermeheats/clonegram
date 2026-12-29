import curses
import os
import queue
import threading

import pytest

from clonegram import __version__, tui


@pytest.fixture(autouse=True)
def _safe_curses(monkeypatch):
    for name in (
        "ACS_HLINE",
        "ACS_VLINE",
        "ACS_ULCORNER",
        "ACS_URCORNER",
        "ACS_LLCORNER",
        "ACS_LRCORNER",
        "A_REVERSE",
        "A_BOLD",
        "A_DIM",
    ):
        if not hasattr(tui.curses, name):
            monkeypatch.setattr(tui.curses, name, 0, raising=False)
    for name in ("echo", "noecho", "curs_set"):
        if not hasattr(tui.curses, name):
            monkeypatch.setattr(tui.curses, name, lambda *_args: None, raising=False)


class FakeWin:
    def __init__(self, keys=None, size=(30, 100), getstr_value=b"42"):
        self.keys = list(keys or [])
        self.size = size
        self.getstr_value = getstr_value
        self.texts = []
        self.timeouts = []

    def getmaxyx(self):
        return self.size

    def addstr(self, *args, **kwargs):
        self.texts.append(args)

    def attron(self, *args, **kwargs):
        pass

    def attroff(self, *args, **kwargs):
        pass

    def hline(self, *args, **kwargs):
        pass

    def vline(self, *args, **kwargs):
        pass

    def addch(self, *args, **kwargs):
        pass

    def erase(self):
        pass

    def refresh(self):
        pass

    def clrtoeol(self):
        pass

    def keypad(self, _value):
        pass

    def timeout(self, value):
        self.timeouts.append(value)

    def getch(self):
        return self.keys.pop(0) if self.keys else ord("q")

    def getstr(self, *_args):
        return self.getstr_value


class StrictWin(FakeWin):
    """FakeWin that raises curses.error when writing goes out of bounds."""

    def _bounds(self, y, x):
        h, w = self.size
        if y < 0 or x < 0 or y >= h or x >= w:
            raise curses.error(f"pos {y},{x} out of {h}x{w}")

    def addstr(self, y, x, text, *args):
        self._bounds(y, x)
        h, w = self.size
        limit = (w - x - 1) if y == h - 1 else (w - x)
        if len(text) > limit:
            raise curses.error(f"addstr overflows {len(text)}>{limit} at {y},{x}")
        super().addstr(y, x, text, *args)

    def addch(self, y, x, ch, *args):
        self._bounds(y, x)
        h, w = self.size
        if y == h - 1 and x == w - 1:
            raise curses.error("addch in bottom-right corner")
        super().addch(y, x, ch, *args)

    def hline(self, y, x, ch, n, *args):
        self._bounds(y, x)
        h, w = self.size
        limit = (w - x - 1) if y == h - 1 else (w - x)
        if n > limit:
            raise curses.error(f"hline overflows {n}>{limit}")
        super().hline(y, x, ch, n)

    def vline(self, y, x, ch, n, *args):
        self._bounds(y, x)
        h, w = self.size
        limit = (h - y - 1) if x == w - 1 else (h - y)
        if n > limit:
            raise curses.error(f"vline overflows {n}>{limit}")
        super().vline(y, x, ch, n)


class ScreenWin(StrictWin):
    """StrictWin that records cells and detects text/border overwrites."""

    def __init__(self, keys=None, size=(30, 100), getstr_value=b"42"):
        super().__init__(keys=keys, size=size, getstr_value=getstr_value)
        self.cells = {}
        self.border_cells = set()
        self.overwrites = []

    def _record_border(self, y, x, ch):
        pos = (y, x)
        char = ch if isinstance(ch, str) else "#"
        if (
            pos in self.cells
            and self.cells[pos] != char
            and pos not in self.border_cells
        ):
            self.overwrites.append((pos, self.cells[pos], char))
        self.cells[pos] = char
        self.border_cells.add(pos)

    def addstr(self, y, x, text, *args):
        super().addstr(y, x, text, *args)
        h, w = self.size
        limit = (w - x - 1) if y == h - 1 else (w - x)
        raw = str(text)
        title_like = raw.startswith(" ")
        for index, char in enumerate(raw[:limit]):
            pos = (y, x + index)
            if pos in self.cells and self.cells[pos] != char:
                if not (pos in self.border_cells and title_like):
                    self.overwrites.append((pos, self.cells[pos], char))
            self.cells[pos] = char
            self.border_cells.discard(pos)

    def addch(self, y, x, ch, *args):
        super().addch(y, x, ch, *args)
        self._record_border(y, x, ch)

    def hline(self, y, x, ch, n, *args):
        super().hline(y, x, ch, n, *args)
        for index in range(n):
            self._record_border(y, x + index, ch)

    def vline(self, y, x, ch, n, *args):
        super().vline(y, x, ch, n, *args)
        for index in range(n):
            self._record_border(y + index, x, ch)

    def erase(self):
        super().erase()
        self.cells.clear()
        self.border_cells.clear()

    def lines(self):
        h, w = self.size
        return [
            "".join(self.cells.get((y, x), " ") for x in range(w)).rstrip()
            for y in range(h)
        ]


def _no_curses(monkeypatch):
    monkeypatch.setattr(tui.curses, "echo", lambda: None, raising=False)
    monkeypatch.setattr(tui.curses, "noecho", lambda: None, raising=False)
    monkeypatch.setattr(tui.curses, "curs_set", lambda _value: None, raising=False)


def _status(**overrides):
    data = {
        "running": True,
        "paused": False,
        "pid": 1,
        "uptime": "1h",
        "sid": None,
        "part": None,
        "tmp": "",
        "done_parts": 0,
        "done_bytes": 0,
        "failed_parts": 0,
        "last": "",
        "rate_mbps": 2.5,
        "eta_hours": 19.0,
        "boot": "enabled",
        "linger": True,
    }
    data.update(overrides)
    return data


def _main_status(**overrides):
    data = {
        "running": True,
        "paused": False,
        "pid": 1,
        "uptime": "1h",
        "part": "sid 1 part 1",
        "tmp": "disk",
        "done": 10,
        "done_bytes": 100,
        "failed": 0,
        "tune": "16/16/200ms/2",
        "rate": 2.5,
        "eta": 19.0,
        "boot": "enabled",
        "linger": True,
        "tail": ["line 1", "line 2"],
    }
    data.update(overrides)
    return data


def _init_main(monkeypatch, **kwargs):
    monkeypatch.setattr(tui, "get_status", kwargs.pop("status", lambda: _main_status()))
    monkeypatch.setattr(tui, "load_totals", lambda: None)
    monkeypatch.setattr(tui.curses, "curs_set", lambda _value: None)
    monkeypatch.setattr(tui.curses, "use_default_colors", lambda: None)
    monkeypatch.setattr(tui.curses, "init_pair", lambda *_args: None)
    if hasattr(tui.curses, "mousemask"):
        monkeypatch.setattr(tui.curses, "mousemask", lambda _mask: None)
    monkeypatch.setattr(tui.tui_config, "load_theme", lambda: "dark")
    monkeypatch.setattr(tui.tui_config, "load_density", lambda: "full")
    for key, value in kwargs.items():
        monkeypatch.setattr(tui, key, value)


def test_version():
    assert __version__ == tui.VERSION
    assert __version__.count(".") == 2


def test_get_status_handles_collect_errors(monkeypatch):
    def fail():
        raise SystemExit("error: invalid JSON in state")

    monkeypatch.setattr(tui, "collect_status", fail)
    status = tui.get_status()
    assert "invalid JSON" in status["error"]
    assert status["running"] is False
    assert tui.worker_state(status)[0] == "STOPPED"


def test_get_status_exposes_collect_error(monkeypatch):
    monkeypatch.setattr(
        tui,
        "collect_status",
        lambda: _status(error="corrupted state", last=""),
    )
    monkeypatch.setattr(tui, "tail_lines", lambda n=3: [])
    status = tui.get_status()
    assert status["error"] == "corrupted state"


def test_get_status_exposes_block_progress(monkeypatch):
    monkeypatch.setattr(
        tui,
        "collect_status",
        lambda: _status(
            block_percent=80.0,
            block_overall_percent=21.4,
            block_items_done=1,
            block_items_total=7,
            block_current_item=2,
            block_eta="3m48s",
            block_speed="572.90 KB/s",
            block_bytes="480.16 MB",
            block_elapsed="14m18s",
            last="",
        ),
    )
    monkeypatch.setattr(tui, "tail_lines", lambda n=3: [])
    status = tui.get_status()
    assert status["block_percent"] == 80.0
    assert status["block_overall_percent"] == 21.4
    assert status["block_items_done"] == 1
    assert status["block_items_total"] == 7
    assert status["block_current_item"] == 2
    assert status["block_eta"] == "3m48s"
    assert status["block_speed"] == "572.90 KB/s"
    assert status["block_bytes"] == "480.16 MB"
    assert status["block_elapsed"] == "14m18s"


def test_draw_dashboard_shows_block_progress(monkeypatch):
    monkeypatch.setattr(tui, "TOTAL_PARTS", 1)
    monkeypatch.setattr(tui, "TOTAL_BYTES", 100)
    win = StrictWin(size=(30, 100))
    tui.draw_dashboard(
        win,
        _main_status(
            block_percent=80.0,
            block_overall_percent=21.4,
            block_current_item=2,
            block_items_total=7,
            block_eta="3m48s",
            block_speed="572.90 KB/s",
            block_bytes="480.16 MB",
            block_elapsed="14m18s",
        ),
        "full",
        3,
        20,
        100,
    )
    text = " ".join(str(item) for args in win.texts for item in args)
    assert "Block" in text
    assert "21.4%" in text
    assert "item 2/7" in text
    assert "~3m48s" in text
    assert "572.90 KB/s" in text
    assert "480.16 MB" in text
    assert "14m18s" in text


def test_draw_dashboard_block_progress_small_screen():
    win = StrictWin(size=(10, 40))
    tui.draw_dashboard(
        win,
        _main_status(block_percent=80.0, block_eta="3m48s"),
        "full",
        1,
        6,
        40,
    )
    text = " ".join(str(item) for args in win.texts for item in args)
    assert "Block" in text
    assert "80.0%" in text

    short = StrictWin(size=(9, 40))
    tui.draw_dashboard(
        short,
        _main_status(block_percent=80.0, block_eta="3m48s"),
        "full",
        3,
        5,
        40,
    )
    text = " ".join(str(item) for args in short.texts for item in args)
    assert "Block" not in text


def test_draw_ui_small_with_block_progress():
    monkeypatch = pytest.MonkeyPatch()
    try:
        monkeypatch.setattr(tui, "TOTAL_PARTS", 10)
        monkeypatch.setattr(tui, "TOTAL_BYTES", 1000)
        st = _main_status(
            block_percent=80.0,
            block_eta="3m48s",
            block_speed="572.90 KB/s",
        )
        for size in ((8, 30), (9, 40), (10, 40), (12, 80), (20, 120)):
            for density in ("full", "essential"):
                win = StrictWin(size=size)
                tui.draw_ui(win, st, 0, {}, density, 0, [], "")
    finally:
        monkeypatch.undo()


def test_draw_dashboard_shows_error(monkeypatch):
    monkeypatch.setattr(tui, "TOTAL_PARTS", 1)
    monkeypatch.setattr(tui, "TOTAL_BYTES", 100)
    win = StrictWin(size=(30, 100))
    tui.draw_dashboard(win, _main_status(error="corrupted state"), "full", 3, 20, 100)
    text = " ".join(str(item) for args in win.texts for item in args)
    assert "ERROR: corrupted state" in text


def test_draw_dashboard_shows_error_on_small_screen():
    win = StrictWin(size=(10, 40))
    tui.draw_dashboard(win, _main_status(error="corrupted state"), "full", 1, 6, 40)
    text = " ".join(str(item) for args in win.texts for item in args)
    assert "ERROR: corrupted state" in text


def test_get_status_exposes_metrics(monkeypatch):
    monkeypatch.setattr(
        tui,
        "collect_status",
        lambda: _status(
            paused=True,
            tmp="ram",
            last="line",
            worker_state="complete",
        ),
    )
    monkeypatch.setattr(tui, "tail_lines", lambda n=3: ["a", "b"])
    status = tui.get_status()
    assert status["paused"] is True
    assert status["tmp"] == "RAM"
    assert status["tail"] == ["a", "b"]
    assert status["rate"] == 2.5
    assert status["eta"] == 19.0
    assert status["boot"] == "enabled"
    assert status["linger"] is True
    assert status["worker_state"] == "complete"


def test_human_units():
    assert tui.human(0) == "0.00 B"
    assert tui.human(1024) == "1.00 KiB"
    assert tui.human(1024**2) == "1.00 MiB"
    assert tui.human(2 * 1024**4) == "2.00 TiB"


def test_load_totals(tmp_path, monkeypatch):
    path = tmp_path / "manifest.json"
    path.write_text('[{"bytes": 100}, {"bytes": 50}]', encoding="utf-8")
    monkeypatch.setattr(tui, "MANIFEST", str(path))
    tui.load_totals()
    assert tui.TOTAL_PARTS == 2
    assert tui.TOTAL_BYTES == 150


def test_load_totals_invalid(tmp_path, monkeypatch):
    path = tmp_path / "manifest.json"
    path.write_text("invalid", encoding="utf-8")
    monkeypatch.setattr(tui, "MANIFEST", str(path))
    tui.load_totals()
    assert tui.TOTAL_PARTS == 0
    assert tui.TOTAL_BYTES == 0


def test_detect_glyphs(monkeypatch):
    monkeypatch.setattr(tui.locale, "getpreferredencoding", lambda _x=False: "UTF-8")
    glyphs = tui.detect_glyphs()
    assert glyphs["run"] == "●"
    assert glyphs["dash"] == "—"
    assert glyphs["ellipsis"] == "…"
    assert glyphs["sep"] == "·"
    monkeypatch.setattr(
        tui.locale, "getpreferredencoding", lambda _x=False: "ANSI_X3.4-1968"
    )
    glyphs = tui.detect_glyphs()
    assert glyphs["run"] == "*"
    assert glyphs["dash"] == "-"
    assert glyphs["ellipsis"] == "..."
    assert glyphs["sep"] == "|"


def test_format_eta():
    assert tui.format_eta(0) == "—"
    assert tui.format_eta(4) == "~4h"
    assert tui.format_eta(72) == "~3.0d"


def test_worker_state():
    assert tui.worker_state({"running": True, "paused": False})[0] == "RUNNING"
    assert tui.worker_state({"running": True, "paused": True})[0] == "PAUSED"
    assert tui.worker_state({"running": False, "paused": False})[0] == "STOPPED"
    assert (
        tui.worker_state(
            {"running": False, "paused": False, "worker_state": "complete"}
        )[0]
        == "COMPLETE"
    )
    assert (
        tui.worker_state(
            {
                "running": False,
                "paused": False,
                "worker_state": "failed_exhausted",
            }
        )[0]
        == "BLOCKED"
    )


def test_get_status_ignores_empty_worker_state(monkeypatch):
    monkeypatch.setattr(
        tui,
        "collect_status",
        lambda: _status(running=False, worker_state=""),
    )
    monkeypatch.setattr(tui, "tail_lines", lambda n=3: [])
    state = tui.get_status()
    assert state["worker_state"] == ""
    assert tui.worker_state(state)[0] == "STOPPED"


def test_tab_layout_invariants():
    for h in range(3, 41):
        spec = tui.tab_layout(h)
        y, height = spec["content"]
        if height:
            assert y >= 1
            assert y + height - 1 <= h - 2
        if spec["tabs"]:
            assert 1 <= spec["tabs"] <= h - 2


def test_draw_tabs_compact(monkeypatch):
    win = StrictWin(size=(10, 30))
    tui.draw_tabs(win, 2, 1, 30)
    text = " ".join(str(item) for args in win.texts for item in args)
    assert "System" in text


def test_draw_ui_dashboard_full(monkeypatch):
    monkeypatch.setattr(tui, "TOTAL_PARTS", 100)
    monkeypatch.setattr(tui, "TOTAL_BYTES", 1000)
    win = StrictWin(size=(30, 100))
    tui.draw_ui(win, _main_status(), 0, {}, "full", 0, [])
    text = " ".join(str(item) for args in win.texts for item in args)
    assert f"CloneGram v{__version__}" in text
    assert "Rate" in text
    assert "ETA" in text
    assert "Boot" in text


def test_draw_ui_dashboard_essential(monkeypatch):
    monkeypatch.setattr(tui, "TOTAL_PARTS", 100)
    monkeypatch.setattr(tui, "TOTAL_BYTES", 1000)
    win = StrictWin(size=(30, 100))
    tui.draw_ui(win, _main_status(), 0, {}, "essential", 0, [])
    text = " ".join(str(item) for args in win.texts for item in args)
    assert "Rate" not in text
    assert "Failures" in text


def test_draw_ui_all_tabs(monkeypatch):
    monkeypatch.setattr(tui, "TOTAL_PARTS", 100)
    monkeypatch.setattr(tui, "TOTAL_BYTES", 1000)
    for tab in range(len(tui.TABS)):
        win = StrictWin(size=(30, 100))
        tui.draw_ui(win, _main_status(), tab, {}, "full", 0, ["line"])


def test_draw_ui_small(monkeypatch):
    monkeypatch.setattr(tui, "TOTAL_PARTS", 100)
    monkeypatch.setattr(tui, "TOTAL_BYTES", 1000)
    for h in range(3, 21):
        for w in (10, 20, 40, 80):
            win = StrictWin(size=(h, w))
            for tab in range(len(tui.TABS)):
                tui.draw_ui(win, _main_status(), tab, {}, "full", 0, ["line"])


def test_action_window_keeps_selection_visible():
    for visible in (1, 2, 3, 10):
        for sel in range(10):
            start, size = tui.action_window(sel, visible, 10)
            assert size == min(visible, 10)
            assert start <= sel < start + size


def test_system_state_and_lines():
    state = tui.system_state({"running": True, "boot": "enabled", "linger": True})
    assert state["installed"] is True
    assert tui.service_lines(state) == [
        ("Active", "RUNNING"),
        ("Boot", "ENABLED"),
        ("Linger", "ON"),
    ]
    missing = tui.system_state({"running": False, "boot": "not-found", "linger": None})
    assert missing["installed"] is False
    assert tui.service_lines(missing)[0] == ("Active", "?")


def test_draw_system(monkeypatch):
    win = StrictWin(size=(30, 100))
    st = _main_status()
    tui.draw_system(win, st, tui.TAB_ACTIONS["system"], 0, 3, 26, 100)
    text = " ".join(str(item) for args in win.texts for item in args)
    assert "Active" in text
    assert "Boot" in text
    assert "Deploy" in text


def test_log_lines_and_draw(tmp_path, monkeypatch):
    log = tmp_path / "forward-run.log"
    log.write_text("a\nb\nc\n", encoding="utf-8")
    monkeypatch.setattr(tui, "current_log", lambda: str(log))
    assert tui.log_lines() == ["a", "b", "c"]
    win = StrictWin(size=(10, 60))
    tui.draw_logs(win, ["a", "b"], 0, 3, 6, 60)


def test_draw_logs_search_and_footer(monkeypatch):
    win = FakeWin(size=(10, 60))
    tui.draw_logs(win, ["error", "ok"], 0, 3, 6, 60, search="error", current=0)
    assert win.texts
    win = FakeWin(size=(30, 100))
    tui.draw_ui(
        win,
        _main_status(),
        5,
        {},
        "full",
        0,
        ["error", "ok"],
        search="error",
        current_match=0,
    )
    assert any("search:" in str(args) for args in win.texts)


def test_find_matches():
    lines = ["Error A", "ok", "error b"]
    assert tui.find_matches(lines, "ERROR") == [0, 2]
    assert tui.find_matches(lines, "") == []
    assert tui.find_matches(lines, "nothing") == []


def test_log_lines_strips_ansi_and_preserves_file(tmp_path, monkeypatch):
    log = tmp_path / "forward-run.log"
    raw = "\x1b[31mERROR boom\x1b[0m\rWARN SKIP\nINFO ok\n"
    log.write_text(raw, encoding="utf-8")
    monkeypatch.setattr(tui, "current_log", lambda: str(log))
    assert tui.log_lines() == ["ERROR boom", "WARN SKIP", "INFO ok"]
    assert log.read_bytes().decode("utf-8") == raw


def test_log_lines_missing_and_empty(tmp_path, monkeypatch):
    monkeypatch.setattr(tui, "current_log", lambda: None)
    assert tui.log_lines() == []
    assert tui.log_empty_reason() == "no log file found"
    empty = tmp_path / "forward-run.log"
    empty.write_text("", encoding="utf-8")
    monkeypatch.setattr(tui, "current_log", lambda: str(empty))
    assert tui.log_lines() == []
    assert tui.log_empty_reason() == "log is empty"
    missing = tmp_path / "missing.log"
    monkeypatch.setattr(tui, "current_log", lambda: str(missing))
    assert tui.log_empty_reason() == "no log file found"


def test_log_lines_and_empty_reason_support_gzip(tmp_path, monkeypatch):
    import gzip

    compressed = tmp_path / "forward-run.log.gz"
    with gzip.open(compressed, "wb") as handle:
        handle.write(b"\x1b[31mERROR boom\x1b[0m\nINFO ok\n")
    monkeypatch.setattr(tui, "current_log", lambda: str(compressed))
    assert tui.log_lines() == ["ERROR boom", "INFO ok"]
    assert tui.log_empty_reason() == "log file unavailable"
    empty = tmp_path / "empty.log.gz"
    with gzip.open(empty, "wb") as handle:
        handle.write(b"")
    monkeypatch.setattr(tui, "current_log", lambda: str(empty))
    assert tui.log_lines() == []
    assert tui.log_empty_reason() == "log is empty"


def test_filter_log_lines_by_level():
    lines = ["INFO ready", "ERROR timeout", "WARN SKIP retry"]
    assert tui.filter_log_lines(lines, "") == lines
    assert tui.filter_log_lines(lines, "error") == ["ERROR timeout"]
    assert tui.filter_log_lines(lines, "warn") == [
        "ERROR timeout",
        "WARN SKIP retry",
    ]


def test_draw_logs_highlights_levels_and_clamps(monkeypatch):
    monkeypatch.setattr(tui, "cp", lambda pair: pair)
    win = FakeWin(size=(10, 60))
    tui.draw_logs(win, ["INFO ok", "ERROR failed", "WARN SKIP"], 0, 1, 6, 60)
    attrs = {args[2]: args[3] for args in win.texts if len(args) == 4 and args[1] == 3}
    assert attrs["ERROR failed"] == 2 | tui.curses.A_BOLD
    assert attrs["WARN SKIP"] == 3 | tui.curses.A_BOLD
    assert attrs["INFO ok"] == 0
    win = FakeWin(size=(10, 60))
    tui.draw_logs(win, ["l1", "l2", "l3", "l4", "l5"], 99, 1, 5, 60)
    texts = [args[2] for args in win.texts if len(args) == 4]
    assert "l5" in texts
    assert "l1" not in texts


def test_clamp_log_top():
    assert tui.clamp_log_top(0, 100, 10) == 0
    assert tui.clamp_log_top(99, 100, 10) == 90
    assert tui.clamp_log_top(50, 3, 10) == 0
    assert tui.clamp_log_top(50, 0, 10) == 0


def test_tail_lines_strips_ansi_and_cr(tmp_path, monkeypatch):
    log = tmp_path / "forward-run.log"
    log.write_text(
        "\x1b[31mERROR boom\x1b[0m\rOK\r\nlast line\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(tui, "current_log", lambda: str(log))
    assert tui.tail_lines(n=2) == ["OK", "last line"]
    assert tui.tail_lines(n=3) == ["ERROR boom", "OK", "last line"]


def test_draw_ui_logs_search_counter_uses_match_ordinal():
    lines = ["ok"] * 10 + ["ERROR here", "ok", "ERROR there"]
    win = StrictWin(size=(30, 100))
    tui.draw_ui(
        win,
        _main_status(),
        5,
        {},
        "full",
        0,
        lines,
        search="error",
        current_match=10,
    )
    text = " ".join(str(item) for args in win.texts for item in args)
    assert "(1/2)" in text
    win = StrictWin(size=(30, 100))
    tui.draw_ui(
        win,
        _main_status(),
        5,
        {},
        "full",
        0,
        lines,
        search="error",
        current_match=12,
    )
    text = " ".join(str(item) for args in win.texts for item in args)
    assert "(2/2)" in text


def test_draw_ui_logs_filter_and_follow_footer():
    win = StrictWin(size=(30, 100))
    tui.draw_ui(
        win,
        _main_status(),
        5,
        {},
        "full",
        0,
        ["ERROR x", "INFO y"],
        filter_level="error",
        follow=True,
    )
    text = " ".join(str(item) for args in win.texts for item in args)
    assert "filter:error" in text
    assert "follow" in text
    assert "/2" in text


def test_draw_ui_logs_clamps_top_on_small_screen():
    for size in ((8, 30), (10, 40), (30, 100)):
        win = StrictWin(size=size)
        tui.draw_ui(
            win,
            _main_status(),
            5,
            {},
            "full",
            999,
            ["x"] * 50,
            filter_level="warn",
            follow=True,
        )
        text = " ".join(str(item) for args in win.texts for item in args)
        assert "/50" in text


def test_main_log_filters_and_follow(monkeypatch):
    calls = []
    loads = []
    raw = ["INFO ready", "ERROR failed", "WARN SKIP retry"]

    def log_lines():
        loads.append(1)
        return list(raw)

    _init_main(
        monkeypatch,
        draw_ui=lambda *a, **k: calls.append(a),
        log_lines=log_lines,
    )
    tui.main(FakeWin([ord("6"), ord("e"), ord("f"), ord("q")]))
    assert any(len(a) > 11 and a[10] == "error" for a in calls)
    assert any(len(a) > 11 and a[11] is True for a in calls)
    assert any(len(a) > 6 and a[2] == 5 and a[6] == ["ERROR failed"] for a in calls)
    assert len(loads) >= 2


def test_main_follow_preserves_search_scroll(monkeypatch):
    calls = []
    lines = ["ERROR first"] + ["info"] * 80
    _init_main(
        monkeypatch,
        draw_ui=lambda *a, **k: calls.append(a),
        log_lines=lambda: list(lines),
    )
    monkeypatch.setattr(tui, "prompt_input", lambda win, label: "ERROR")
    tui.main(FakeWin([ord("6"), ord("f"), ord("/"), ord("q")]))
    search_calls = [
        a
        for a in calls
        if len(a) > 11 and a[2] == 5 and a[8] == "ERROR" and a[11] is True
    ]
    assert search_calls
    assert search_calls[-1][5] == 0


def test_main_follow_preserves_manual_scroll(monkeypatch):
    calls = []
    lines = ["line"] * 80
    _init_main(
        monkeypatch,
        draw_ui=lambda *a, **k: calls.append(a),
        log_lines=lambda: list(lines),
    )
    tui.main(FakeWin([ord("6"), ord("f"), ord("g"), ord("q")]))
    follow_calls = [a for a in calls if len(a) > 11 and a[2] == 5 and a[11] is True]
    assert follow_calls
    assert follow_calls[-1][5] == 0


def test_tab_spans_and_mouse_target():
    spans = tui.tab_spans(100)
    assert [index for _, _, index in spans] == [0, 1, 2, 3, 4, 5]
    assert tui.tab_spans(10) == []
    win = FakeWin(size=(30, 100))
    assert tui.mouse_target(0, {}, win, 1, spans[1][0]) == ("tab", 1)
    assert tui.mouse_target(1, {}, win, 4, 4) == ("action", 0)


def test_main_mouse_tab(monkeypatch):
    seen = []
    _init_main(monkeypatch, draw_ui=lambda win, st, tab, *args: seen.append(tab))
    spans = tui.tab_spans(100)
    button = getattr(tui.curses, "BUTTON1_CLICKED", 1)
    monkeypatch.setattr(tui.curses, "getmouse", lambda: (0, spans[1][0], 1, 0, button))
    tui.main(FakeWin([tui.curses.KEY_MOUSE, ord("q")]))
    assert 1 in seen


def test_main_log_search(monkeypatch):
    seen = []
    _init_main(
        monkeypatch,
        draw_ui=lambda *args: seen.append(args),
        log_lines=lambda: ["ok", "Error", "error"],
    )
    monkeypatch.setattr(tui, "prompt_input", lambda win, label: "error")
    tui.main(FakeWin([ord("6"), ord("/"), ord("n"), ord("N"), 27, ord("q")]))
    assert any(len(args) > 8 and args[8] == "error" for args in seen)


def test_current_log_prefers_main_log(tmp_path, monkeypatch):
    log = tmp_path / "run.log"
    log.write_text("x", encoding="utf-8")
    monkeypatch.setattr(tui, "LOG", str(log))
    assert tui.current_log() == str(log)


def test_current_log_latest_part_log(tmp_path, monkeypatch):
    logs = tmp_path / "forward-logs"
    logs.mkdir()
    old = logs / "1-1.log"
    new = logs / "2-1.log"
    old.write_text("old", encoding="utf-8")
    new.write_text("new", encoding="utf-8")
    os.utime(old, (1, 1))
    os.utime(new, (2, 2))
    monkeypatch.setattr(tui, "LOG", str(tmp_path / "missing.log"))
    monkeypatch.setattr(tui.paths, "LOG_DIR", str(logs))
    assert tui.current_log() == str(new)


def test_prompt_input_and_confirm(monkeypatch):
    _no_curses(monkeypatch)
    win = FakeWin(getstr_value=b" 42 ")
    assert tui.prompt_input(win, "sid") == "42"
    monkeypatch.setattr(tui, "prompt_input", lambda win, label: "y")
    assert tui.confirm(win, "ok?") is True
    monkeypatch.setattr(tui, "prompt_input", lambda win, label: "yes")
    assert tui.confirm(win, "ok?") is True
    monkeypatch.setattr(tui, "prompt_input", lambda win, label: "n")
    assert tui.confirm(win, "ok?") is False
    monkeypatch.setattr(tui, "prompt_input", lambda win, label: "no")
    assert tui.confirm(win, "ok?") is False


def test_choose_enter_and_cancel():
    options = [("a", "A"), ("b", "B")]
    win = FakeWin([ord("j"), 10])
    assert tui.choose(win, "choose", options) == "b"
    win = FakeWin([ord("q")])
    assert tui.choose(win, "choose", options) is None


def test_prompt_input_tiny_returns_empty():
    win = FakeWin(size=(2, 5))
    assert tui.prompt_input(win, "x") == ""


def test_dispatch_worker_actions(monkeypatch):
    calls = []
    monkeypatch.setattr(
        tui, "run_action", lambda win, title, argv, *a, **k: calls.append(argv)
    )
    monkeypatch.setattr(tui, "confirm", lambda win, msg: False)
    tui.dispatch_action(None, "worker", "start")
    tui.dispatch_action(None, "worker", "stop")
    assert calls == [["start"]]
    monkeypatch.setattr(tui, "confirm", lambda win, msg: True)
    tui.dispatch_action(None, "worker", "stop")
    assert calls[-1] == ["stop"]


def test_dispatch_settings(monkeypatch):
    seen = []
    monkeypatch.setattr(tui, "perf_screen", lambda win, *a, **k: seen.append("perf"))
    monkeypatch.setattr(
        tui, "bootstrap_screen", lambda win, *a, **k: seen.append("bootstrap")
    )
    monkeypatch.setattr(
        tui, "backup_screen", lambda win, *a, **k: seen.append("backup")
    )
    tui.dispatch_action(None, "settings", "perf")
    tui.dispatch_action(None, "settings", "bootstrap")
    tui.dispatch_action(None, "settings", "backup")
    assert seen == ["perf", "bootstrap", "backup"]


def test_run_maintenance_verify(monkeypatch):
    calls = []
    monkeypatch.setattr(tui, "prompt_input", lambda win, label: "42")
    monkeypatch.setattr(
        tui, "run_action", lambda win, title, argv, *a, **k: calls.append(argv)
    )
    tui.run_maintenance(None, "verify")
    assert calls == [["verify-topic", "42"]]


def test_run_maintenance_repair_force(monkeypatch):
    calls = []
    answers = iter([True, True])
    monkeypatch.setattr(tui, "prompt_input", lambda win, label: "42")
    monkeypatch.setattr(tui, "confirm", lambda win, msg: next(answers))
    monkeypatch.setattr(
        tui, "run_action", lambda win, title, argv, *a, **k: calls.append(argv)
    )
    tui.run_maintenance(None, "repair")
    assert calls == [["repair-topic", "42", "-y", "--force-extras"]]


def test_run_maintenance_reset(monkeypatch):
    calls = []
    monkeypatch.setattr(tui, "prompt_input", lambda win, label: "42")
    monkeypatch.setattr(tui, "confirm", lambda win, msg: True)
    monkeypatch.setattr(
        tui, "run_action", lambda win, title, argv, *a, **k: calls.append(argv)
    )
    tui.run_maintenance(None, "reset")
    assert calls == [["reset-topic", "42", "-y"]]


def test_run_deploy(monkeypatch):
    calls = []
    answers = iter(["docker", "disk"])
    monkeypatch.setattr(tui, "choose", lambda win, title, opts, *a, **k: next(answers))
    monkeypatch.setattr(tui, "confirm", lambda win, msg: True)
    monkeypatch.setattr(
        tui, "run_action", lambda win, title, argv, *a, **k: calls.append(argv)
    )
    tui.run_deploy(None)
    assert calls == [["deploy", "--runtime", "docker", "--tmp-mode", "disk", "--yes"]]


def test_dispatch_system_deploy(monkeypatch):
    seen = []
    monkeypatch.setattr(tui, "run_deploy", lambda win, *a, **k: seen.append(True))
    tui.dispatch_action(None, "system", "deploy")
    assert seen == [True]


def test_main_tab_switching(monkeypatch):
    seen = []
    _init_main(
        monkeypatch,
        draw_ui=lambda win, st, tab, *args: seen.append(tab),
        log_lines=lambda: ["x"],
    )
    win = FakeWin([ord("2"), 9, ord("6"), 9, ord("q")])
    tui.main(win)
    assert seen[:5] == [0, 1, 2, 5, 0]


def test_main_density_toggle(monkeypatch):
    saved = []
    _init_main(monkeypatch, draw_ui=lambda *args: None)
    monkeypatch.setattr(tui.tui_config, "load_density", lambda: "full")
    monkeypatch.setattr(
        tui.tui_config, "save_density", lambda value: saved.append(value)
    )
    tui.main(FakeWin([ord("d"), ord("q")]))
    assert saved == ["essential"]


def test_set_theme(monkeypatch):
    old = tui.THEME
    pairs = []
    monkeypatch.setattr(tui.curses, "use_default_colors", lambda: None)
    monkeypatch.setattr(tui.curses, "init_pair", lambda *args: pairs.append(args))
    try:
        assert tui.set_theme("mono") == "mono"
        assert tui.cp(1) == 0
        assert tui.set_theme("invalid") == "dark"
        assert pairs
    finally:
        tui.THEME = old


def test_main_theme_toggle(monkeypatch):
    saved = []
    _init_main(monkeypatch, draw_ui=lambda *args: None)
    monkeypatch.setattr(tui.tui_config, "load_theme", lambda: "dark")
    monkeypatch.setattr(tui.tui_config, "save_theme", lambda value: saved.append(value))
    monkeypatch.setattr(tui, "set_theme", lambda theme: theme)
    tui.main(FakeWin([ord("t"), ord("q")]))
    assert saved == ["light"]


def test_main_handles_resize(monkeypatch):
    class ResizeWin(FakeWin):
        def getch(self):
            ch = super().getch()
            if ch == curses.KEY_RESIZE:
                self.size = (18, 60)
            return ch

    _init_main(monkeypatch, draw_ui=lambda *args: None)
    tui.main(ResizeWin([curses.KEY_RESIZE, ord("q")]))


def test_main_survives_transient_draw_error(monkeypatch):
    calls = []

    def flaky(*args):
        calls.append(1)
        if len(calls) == 1:
            raise curses.error("boom")

    _init_main(monkeypatch, draw_ui=flaky)
    tui.main(FakeWin([ord("q")]))
    assert len(calls) == 2


def test_perf_rows():
    rows = tui.perf_rows({"threads": 16, "pool": 16, "delay": "200ms", "limit": 2})
    assert rows == [
        ("threads", "16", "1..16"),
        ("pool", "16", "1..64"),
        ("delay", "200ms", "0/200ms/1s"),
        ("limit", "2", "1..8"),
    ]


def test_perf_screen_edit_save_restart(tmp_path, monkeypatch):
    monkeypatch.setenv("CLONEGRAM_ENV_FILE", str(tmp_path / "env"))
    for name in (
        "CLONEGRAM_TDL_THREADS",
        "CLONEGRAM_TDL_POOL",
        "CLONEGRAM_TDL_DELAY",
        "CLONEGRAM_TDL_LIMIT",
    ):
        monkeypatch.delenv(name, raising=False)
    saved = {}
    restarted = []
    monkeypatch.setattr(tui.tuning, "write_file", lambda values: saved.update(values))
    monkeypatch.setattr(
        tui.service, "request_restart", lambda: restarted.append(True) or True
    )
    _no_curses(monkeypatch)
    win = FakeWin(keys=[curses.KEY_ENTER, ord("s"), ord("q")], getstr_value=b"8")
    tui.perf_screen(win)
    assert saved["threads"] == 8
    assert saved["pool"] == 16
    assert restarted == [True]
    assert win.timeouts[-1] == 1000


def test_bootstrap_rows():
    assert tui.bootstrap_rows(True, "2", "GiB") == [
        ("Split", "Yes"),
        ("Size", "2 GiB"),
        ("Unit", "GiB"),
        ("Preserve", "Yes"),
    ]
    assert tui.bootstrap_rows(True, "2", "GiB", content_aware=False) == [
        ("Split", "Yes"),
        ("Size", "2 GiB"),
        ("Unit", "GiB"),
        ("Preserve", "No"),
    ]
    assert tui.bootstrap_rows(False, "2", "GiB") == [
        ("Split", "No"),
        ("Size", "-"),
        ("Unit", "-"),
        ("Preserve", "No"),
    ]


def test_bootstrap_preview_builds_command(monkeypatch):
    seen = {}

    class Result:
        returncode = 0
        stdout = '{"blocks": 2}'
        stderr = ""

    def fake_run(cmd, **kwargs):
        seen["cmd"] = cmd
        return Result()

    monkeypatch.setattr(tui.subprocess, "run", fake_run)
    assert tui._bootstrap_preview("2GiB", True) == {"blocks": 2}
    cmd = seen["cmd"]
    assert "--dry-run" in cmd and "--json" in cmd
    assert cmd[cmd.index("--size") + 1] == "2GiB"
    assert "--content-aware" in cmd
    assert "--no-split" not in cmd

    tui._bootstrap_preview("2GiB", True, content_aware=False)
    assert "--content-aware" not in seen["cmd"]

    tui._bootstrap_preview("2GiB", False)
    assert "--no-split" in seen["cmd"]


def test_bootstrap_apply_adds_yes(monkeypatch):
    calls = []
    monkeypatch.setattr(tui, "confirm", lambda win, msg: True)
    monkeypatch.setattr(
        tui, "run_action", lambda win, title, argv, *a, **k: calls.append(argv)
    )
    tui._bootstrap_apply(None, "2GiB", True, {"needs_yes": True, "done_affected": 2})
    assert calls == [
        ["bootstrap", "--split", "--size", "2GiB", "--content-aware", "-y"]
    ]
    tui._bootstrap_apply(None, "2GiB", False, {"needs_yes": False})
    assert calls[-1] == ["bootstrap", "--no-split"]


def test_preview_results_ignore_stale_request():
    results = queue.Queue()
    results.put((1, {"blocks": 1}))
    results.put((2, {"blocks": 2}))
    results.put((1, {"blocks": 9}))
    assert tui._preview_results(results, 2) == ({"blocks": 2}, True)

    stale = queue.Queue()
    stale.put((1, {"blocks": 1}))
    assert tui._preview_results(stale, 2) == (None, False)


def test_bootstrap_screen_small(monkeypatch):
    monkeypatch.setattr(
        tui, "_bootstrap_preview", lambda target, split, content_aware: {"blocks": 2}
    )
    win = StrictWin(size=(10, 40), keys=[ord("q")])
    tui.bootstrap_screen(win)
    assert win.timeouts[-1] == 1000


def test_backup_rows():
    settings = {
        "dir": "/tmp/backups",
        "enabled": True,
        "keep": 14,
        "include_raw": True,
    }
    assert tui.backup_rows(settings) == [
        ("Target", "/tmp/backups"),
        ("Automatic", "Yes"),
        ("Retention", "14"),
        ("Full-raw", "Yes"),
    ]
    settings["enabled"] = False
    settings["include_raw"] = False
    assert tui.backup_rows(settings)[1:] == [
        ("Automatic", "No"),
        ("Retention", "14"),
        ("Full-raw", "No"),
    ]


def test_backup_screen_toggle_save_run(monkeypatch):
    settings = {
        "dir": "/tmp/backups",
        "enabled": False,
        "keep": 14,
        "include_raw": True,
    }
    saved = []
    runs = []
    monkeypatch.setattr(tui.backup, "load_settings", lambda: dict(settings))
    monkeypatch.setattr(tui.backup, "list_backups", lambda settings=None: [])
    monkeypatch.setattr(tui.backup, "timer_state", lambda: "inactive")
    monkeypatch.setattr(
        tui.backup,
        "save_settings",
        lambda values: saved.append(dict(values)) or dict(values),
    )
    monkeypatch.setattr(tui.backup, "apply_timer", lambda settings=None, quiet=False: 0)
    monkeypatch.setattr(
        tui, "run_action", lambda win, title, argv, *a, **k: runs.append(argv) or 0
    )
    win = FakeWin([ord("j"), 10, ord("s"), ord("r"), ord("q")])
    tui.backup_screen(win)
    assert saved and saved[0]["enabled"] is True
    assert runs == [["backup", "run"]]
    assert win.timeouts[-1] == 1000


def test_backup_screen_edit_dest_small(monkeypatch):
    settings = {
        "dir": "/tmp/backups",
        "enabled": False,
        "keep": 14,
        "include_raw": True,
    }
    saved = []
    monkeypatch.setattr(tui.backup, "load_settings", lambda: dict(settings))
    monkeypatch.setattr(tui.backup, "list_backups", lambda settings=None: [])
    monkeypatch.setattr(tui.backup, "timer_state", lambda: "inactive")
    monkeypatch.setattr(
        tui.backup,
        "save_settings",
        lambda values: saved.append(dict(values)) or dict(values),
    )
    monkeypatch.setattr(tui.backup, "apply_timer", lambda settings=None, quiet=False: 0)
    monkeypatch.setattr(tui, "prompt_input", lambda win, label: "/tmp/new")
    win = StrictWin(size=(20, 80), keys=[10, ord("s"), ord("q")])
    tui.backup_screen(win)
    assert saved and saved[0]["dir"] == "/tmp/new"


def test_backup_screen_invalid_keep_and_timer_failure(monkeypatch):
    settings = {
        "dir": "/tmp/backups",
        "enabled": False,
        "keep": 14,
        "include_raw": True,
    }
    saved = []
    monkeypatch.setattr(tui.backup, "load_settings", lambda: dict(settings))
    monkeypatch.setattr(tui.backup, "list_backups", lambda settings=None: [])
    monkeypatch.setattr(tui.backup, "timer_state", lambda: "inactive")
    monkeypatch.setattr(
        tui.backup,
        "save_settings",
        lambda values: saved.append(dict(values)) or dict(values),
    )
    monkeypatch.setattr(tui, "prompt_input", lambda win, label: "0")
    tui.backup_screen(FakeWin([ord("j"), ord("j"), 10, ord("q")]))
    assert not saved

    def fail_timer(settings=None, quiet=False):
        raise OSError("boom")

    monkeypatch.setattr(tui.backup, "apply_timer", fail_timer)
    tui.backup_screen(FakeWin([ord("j"), 10, ord("s"), ord("q")]))
    assert [item["enabled"] for item in saved] == [True, False]


def test_backup_screen_rolls_back_full_settings(monkeypatch):
    initial = {
        "dir": "/tmp/backups",
        "enabled": False,
        "keep": 14,
        "include_raw": True,
    }
    saved = []
    monkeypatch.setattr(tui.backup, "load_settings", lambda: dict(initial))
    monkeypatch.setattr(tui.backup, "list_backups", lambda settings=None: [])
    monkeypatch.setattr(tui.backup, "timer_state", lambda: "inactive")
    monkeypatch.setattr(
        tui.backup,
        "save_settings",
        lambda values: saved.append(dict(values)) or dict(values),
    )
    monkeypatch.setattr(tui.backup, "apply_timer", lambda settings=None, quiet=False: 1)
    monkeypatch.setattr(tui, "prompt_input", lambda win, label: "/tmp/new")
    win = FakeWin([10, ord("j"), 10, ord("s"), ord("q")])
    tui.backup_screen(win)
    assert saved[0]["dir"] == "/tmp/new"
    assert saved[0]["enabled"] is True
    assert saved[-1] == initial
    text = " ".join(str(item) for args in win.texts for item in args)
    assert "timer failed (1); previous settings restored" in text


def test_run_wraps_curses(monkeypatch):
    monkeypatch.setattr(tui, "get_status", lambda: _main_status())
    monkeypatch.setattr(tui, "load_totals", lambda: None)
    monkeypatch.setattr(tui.curses, "curs_set", lambda _value: None)
    monkeypatch.setattr(tui.curses, "use_default_colors", lambda: None)
    monkeypatch.setattr(tui.curses, "init_pair", lambda *_args: None)
    monkeypatch.setattr(tui.curses, "wrapper", lambda fn: fn(FakeWin([ord("q")])))
    assert tui.run() == 0


def test_main_survives_status_errors(monkeypatch):
    seen = []
    calls = []

    def flaky_status():
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("boom in status")
        return _main_status()

    _init_main(
        monkeypatch,
        status=flaky_status,
        draw_ui=lambda win, st, tab, *args: seen.append(st),
    )
    tui.main(FakeWin([ord("q")]))
    assert len(calls) == 1
    assert "boom in status" in seen[0]["error"]


class FakePopen:
    def __init__(self, returncode=0):
        self.stdout = []
        self.returncode = returncode

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        return self.returncode

    def terminate(self):
        pass

    def kill(self):
        pass


def test_run_action_returns_code(monkeypatch):
    monkeypatch.setattr(tui.subprocess, "Popen", lambda *a, **k: FakePopen(0))
    win = FakeWin([ord("q"), ord("q")])
    assert tui.run_action(win, "status", ["status"]) == 0
    monkeypatch.setattr(tui.subprocess, "Popen", lambda *a, **k: FakePopen(2))
    assert tui.run_action(win, "status", ["status"]) == 2


class BlockingStdout:
    def __init__(self):
        self.released = threading.Event()

    def __iter__(self):
        return self

    def __next__(self):
        self.released.wait(1)
        raise StopIteration


class CancelPopen(FakePopen):
    def __init__(self):
        super().__init__(None)
        self.stdout = BlockingStdout()
        self.signals = []

    def send_signal(self, sig):
        self.signals.append(sig)
        self.returncode = -sig
        self.stdout.released.set()

    def terminate(self):
        self.send_signal(15)


def test_run_action_cancel_resumes_pausing_command(monkeypatch, tmp_path):
    monkeypatch.setattr(tui.paths, "PAUSE", str(tmp_path / "pause"))
    monkeypatch.setattr(tui.paths, "PAUSED", str(tmp_path / "paused"))
    resumes = []
    monkeypatch.setattr(tui.service, "resume", lambda: resumes.append("resume"))

    proc = CancelPopen()
    monkeypatch.setattr(tui.subprocess, "Popen", lambda *a, **k: proc)
    win = FakeWin([3, 10, ord("q")])
    rc = tui.run_action(win, "verify", ["verify-topic", "1"])
    assert proc.signals == [tui.signal.SIGINT]
    assert resumes == ["resume"]
    assert rc == -tui.signal.SIGINT

    resumes.clear()
    proc2 = CancelPopen()
    monkeypatch.setattr(tui.subprocess, "Popen", lambda *a, **k: proc2)
    win2 = FakeWin([3, 10, ord("q")])
    tui.run_action(win2, "status", ["status"])
    assert resumes == []

    resumes.clear()
    (tmp_path / "pause").write_text("", encoding="utf-8")
    proc3 = CancelPopen()
    monkeypatch.setattr(tui.subprocess, "Popen", lambda *a, **k: proc3)
    win3 = FakeWin([3, 10, ord("q")])
    tui.run_action(win3, "verify", ["verify-topic", "1"])
    assert resumes == []


def test_dispatch_worker_returns_message(monkeypatch):
    monkeypatch.setattr(tui, "run_action", lambda *a, **k: 0)
    monkeypatch.setattr(tui, "confirm", lambda win, msg: False)
    assert tui.dispatch_action(None, "worker", "start") == "start: ok"
    assert tui.dispatch_action(None, "worker", "stop") is None
    monkeypatch.setattr(tui, "confirm", lambda win, msg: True)
    monkeypatch.setattr(tui, "run_action", lambda *a, **k: 2)
    assert tui.dispatch_action(None, "worker", "stop") == "stop: failed (2)"


def test_dispatch_maintenance_returns_message(monkeypatch):
    monkeypatch.setattr(tui, "prompt_input", lambda win, label: "42")
    monkeypatch.setattr(tui, "run_action", lambda *a, **k: 0)
    assert tui.run_maintenance(None, "verify") == "verify 42: ok"


def test_draw_ui_toast(monkeypatch):
    monkeypatch.setattr(tui, "TOTAL_PARTS", 100)
    monkeypatch.setattr(tui, "TOTAL_BYTES", 1000)
    win = StrictWin(size=(30, 100))
    tui.draw_ui(win, _main_status(), 0, {}, "full", 0, [], "saved")
    text = " ".join(str(item) for args in win.texts for item in args)
    assert "saved" in text


def test_draw_ui_logs_footer(monkeypatch):
    win = StrictWin(size=(30, 100))
    tui.draw_ui(win, _main_status(), 5, {}, "full", 10, ["x"] * 100)
    text = " ".join(str(item) for args in win.texts for item in args)
    assert "11-" in text
    assert "/100" in text


def test_main_l_opens_logs(monkeypatch):
    seen = []
    _init_main(
        monkeypatch,
        draw_ui=lambda win, st, tab, *args: seen.append(tab),
        log_lines=lambda: ["x"],
    )
    tui.main(FakeWin([ord("l"), ord("q")]))
    assert seen[:2] == [0, 5]


def test_dashboard_small_width_keeps_status_and_percent(monkeypatch):
    monkeypatch.setattr(tui, "TOTAL_PARTS", 100)
    monkeypatch.setattr(tui, "TOTAL_BYTES", 1000)
    win = ScreenWin(size=(8, 30))
    tui.draw_ui(win, _main_status(), 0, {}, "full", 0, [])
    lines = win.lines()
    assert "RUNNING" in lines[3]
    assert "10.00%" in lines[3]
    assert win.overwrites == []


def test_dashboard_golden_rows(monkeypatch):
    monkeypatch.setattr(tui, "TOTAL_PARTS", 10)
    monkeypatch.setattr(tui, "TOTAL_BYTES", 1000)
    for size in ((24, 80), (40, 120)):
        win = ScreenWin(size=size)
        tui.draw_ui(win, _main_status(), 0, {}, "full", 0, [])
        lines = win.lines()
        assert lines[0].startswith(" CloneGram v")
        assert "Dashboard" in lines[1]
        assert lines[3].startswith("  ● RUNNING for 1h")
        assert "10.00%" in lines[3]
        assert lines[4].startswith("  Part    sid 1 part 1")
        assert "Rate" in lines[5]
        assert "Failures" in lines[6]
        assert not win.overwrites
    win = ScreenWin(size=(8, 30))
    tui.draw_ui(win, _main_status(), 0, {}, "essential", 0, [])
    lines = win.lines()
    assert "RUNNING" in lines[3]
    assert "10.00%" in lines[3]
    assert "Rate" not in "\n".join(lines)
    assert not win.overwrites


def test_draw_ui_size_density_matrix_has_no_overwrites(monkeypatch):
    monkeypatch.setattr(tui, "TOTAL_PARTS", 100)
    monkeypatch.setattr(tui, "TOTAL_BYTES", 1000)
    sizes = ((8, 30), (10, 40), (20, 80), (30, 100), (24, 80), (40, 120))
    for size in sizes:
        for density in ("full", "essential"):
            for tab in range(len(tui.TABS)):
                win = ScreenWin(size=size)
                tui.draw_ui(
                    win,
                    _main_status(),
                    tab,
                    {},
                    density,
                    0,
                    ["ERROR x", "INFO ok"],
                )
                assert not win.overwrites, (size, density, tab, win.overwrites[:5])
    win = ScreenWin(size=(8, 30))
    tui.draw_ui(
        win,
        _main_status(error="corrupted state"),
        0,
        {},
        "full",
        0,
        [],
    )
    assert not win.overwrites
    win = ScreenWin(size=(8, 30))
    tui.draw_ui(win, _main_status(), 0, {}, "full", 0, [], "saved")
    assert not win.overwrites


def test_help_lines_cover_all_tabs_and_keys():
    for _label, key in tui.TABS:
        lines = tui.help_lines(key)
        assert lines
        assert any("Tab" in line for line in lines)
        assert any("q" in line for line in lines)
    logs = " ".join(tui.help_lines("logs"))
    for token in ("search", "errors", "warnings", "follow", "reload"):
        assert token in logs


def test_help_overlay_closes_and_renders_small():
    for close_key in (ord("?"), ord("q"), 27):
        win = StrictWin(size=(8, 30), keys=[close_key])
        tui.help_overlay(win, "logs")
        text = " ".join(str(item) for args in win.texts for item in args)
        assert "Help" in text
        assert "Tab/Shift+Tab" in text
        assert "? / Esc / q close" in text
        assert win.timeouts[-1] == 1000
    win = StrictWin(size=(8, 30), keys=[curses.KEY_RESIZE, ord("x"), ord("q")])
    tui.help_overlay(win, "dashboard")
    assert win.timeouts[-1] == 1000


def test_main_help_preserves_state(monkeypatch):
    calls = []
    _init_main(
        monkeypatch,
        draw_ui=lambda *a, **k: calls.append(a),
        log_lines=lambda: ["INFO ok", "ERROR bad"],
    )
    tui.main(FakeWin([ord("6"), ord("e"), ord("f"), ord("?"), ord("?"), ord("q")]))
    logged = [a for a in calls if len(a) > 11 and a[2] == 5]
    assert any(a[10] == "error" and a[11] is True for a in logged)


def test_footers_include_help():
    for size in ((30, 100), (8, 30)):
        for tab in range(len(tui.TABS)):
            win = ScreenWin(size=size)
            tui.draw_ui(win, _main_status(), tab, {}, "full", 0, ["INFO ok"])
            assert "? help" in win.lines()[-1], (size, tab)
    win = ScreenWin(size=(30, 100))
    tui.draw_ui(
        win,
        _main_status(),
        5,
        {},
        "full",
        0,
        ["ERROR x"],
        search="error",
        current_match=0,
    )
    assert "? help" in win.lines()[-1]


def test_draw_logs_empty_message():
    win = StrictWin(size=(10, 60))
    tui.draw_logs(win, [], 0, 1, 6, 60, empty_message="no matching lines")
    text = " ".join(str(item) for args in win.texts for item in args)
    assert "no matching lines" in text
    assert "log vazio" not in text


def test_main_logs_filter_empty_message(monkeypatch):
    calls = []
    _init_main(
        monkeypatch,
        draw_ui=lambda *a, **k: calls.append(a),
        log_lines=lambda: ["INFO ok"],
    )
    tui.main(FakeWin([ord("6"), ord("e"), ord("q")]))
    filtered = [a for a in calls if len(a) > 12 and a[2] == 5 and a[10] == "error"]
    assert filtered
    assert filtered[-1][12] == "no matching lines"


def test_draw_logs_severity_markers_even_mono(monkeypatch):
    monkeypatch.setattr(tui, "cp", lambda pair: 0)
    win = FakeWin(size=(10, 60))
    tui.draw_logs(win, ["ERROR fail", "WARN skip", "INFO ok"], 0, 1, 6, 60)
    cells = {
        (args[0], args[1]): args[2]
        for args in win.texts
        if len(args) == 4 and args[1] == 2
    }
    assert cells[(2, 2)] == "!"
    assert cells[(3, 2)] == "~"
    assert cells[(4, 2)] == " "


def test_run_maintenance_rejects_invalid_sid(monkeypatch):
    for value in ("", "abc", "-1", "²"):
        monkeypatch.setattr(tui, "prompt_input", lambda win, label, value=value: value)
        assert tui.run_maintenance(None, "verify") == "error: sid must be numeric"


def test_perf_screen_save_error_and_footer(monkeypatch, tmp_path):
    monkeypatch.setenv("CLONEGRAM_ENV_FILE", str(tmp_path / "env"))
    for name in (
        "CLONEGRAM_TDL_THREADS",
        "CLONEGRAM_TDL_POOL",
        "CLONEGRAM_TDL_DELAY",
        "CLONEGRAM_TDL_LIMIT",
    ):
        monkeypatch.delenv(name, raising=False)
    _no_curses(monkeypatch)

    def fail_write(_values):
        raise OSError("readonly")

    monkeypatch.setattr(tui.tuning, "write_file", fail_write)
    monkeypatch.setattr(
        tui.service,
        "request_restart",
        lambda: (_ for _ in ()).throw(AssertionError("must not restart")),
    )
    win = FakeWin([ord("s"), ord("q")])
    tui.perf_screen(win)
    text = " ".join(str(item) for args in win.texts for item in args)
    assert "error:" in text
    assert "readonly" in text
    assert "↑↓" in text


def test_main_preference_save_error_toast(monkeypatch):
    calls = []

    def fail_save(_value):
        raise OSError("readonly")

    _init_main(monkeypatch, draw_ui=lambda *a, **k: calls.append(a))
    monkeypatch.setattr(tui.tui_config, "save_density", fail_save)
    monkeypatch.setattr(tui.tui_config, "save_theme", fail_save)
    tui.main(FakeWin([ord("d"), ord("t"), ord("q")]))
    toasts = [str(a[7]) for a in calls if len(a) > 7]
    assert any("error:" in toast for toast in toasts)


class ImmediateThread:
    def __init__(self, target, daemon=False):
        self.target = target
        self.daemon = daemon

    def start(self):
        self.target()


def test_bootstrap_screen_small_error_and_legend(monkeypatch):
    monkeypatch.setattr(tui, "_bootstrap_preview", lambda *args: {"error": "boom"})
    monkeypatch.setattr(tui.threading, "Thread", ImmediateThread)
    win = ScreenWin(size=(8, 30), keys=[ord("q")])
    tui.bootstrap_screen(win)
    text = " ".join(win.lines())
    assert "error: boom" in text
    assert not win.overwrites
    monkeypatch.setattr(
        tui, "_bootstrap_preview", lambda *args: {"error": "error: boom"}
    )
    win = ScreenWin(size=(8, 30), keys=[ord("q")])
    tui.bootstrap_screen(win)
    text = "\n".join(win.lines())
    assert "error: boom" in text
    assert "error: error:" not in text
    win = StrictWin(size=(24, 80), keys=[ord("q")])
    tui.bootstrap_screen(win)
    text = " ".join(str(item) for args in win.texts for item in args)
    assert "p preview" in text
    assert "u unit" in text


def test_backup_screen_small_message_visible(monkeypatch):
    settings = {
        "dir": "/tmp/backups",
        "enabled": False,
        "keep": 14,
        "include_raw": True,
    }
    monkeypatch.setattr(tui.backup, "load_settings", lambda: dict(settings))
    monkeypatch.setattr(tui.backup, "list_backups", lambda settings=None: [])
    monkeypatch.setattr(tui.backup, "timer_state", lambda: "inactive")
    monkeypatch.setattr(tui, "prompt_input", lambda win, label: "0")
    win = ScreenWin(size=(8, 30), keys=[ord("j"), ord("j"), 10, ord("q")])
    tui.backup_screen(win)
    text = " ".join(win.lines())
    assert "error: retention" in text
    assert not win.overwrites


def test_run_action_small_sizes_no_overwrites(monkeypatch):
    monkeypatch.setattr(tui.subprocess, "Popen", lambda *a, **k: FakePopen(0))
    _no_curses(monkeypatch)
    for size in ((8, 30), (10, 40), (24, 80), (40, 120)):
        win = ScreenWin(size=size, keys=[ord("q"), ord("q")])
        assert tui.run_action(win, "status", ["status"]) == 0
        assert not win.overwrites, (size, win.overwrites[:5])


def test_choose_small_strict():
    win = StrictWin(size=(8, 30), keys=[ord("q")])
    assert tui.choose(win, "Runtime", [("a", "Option A"), ("b", "Option B")]) is None


def test_format_eta_glyph_fallback(monkeypatch):
    monkeypatch.setitem(tui.GLYPHS, "dash", "-")
    assert tui.format_eta(0) == "-"


def test_backup_screen_low_heights_message_no_overwrite(monkeypatch):
    settings = {
        "dir": "/tmp/backups",
        "enabled": False,
        "keep": 14,
        "include_raw": True,
    }
    monkeypatch.setattr(tui.backup, "load_settings", lambda: dict(settings))
    monkeypatch.setattr(tui.backup, "list_backups", lambda settings=None: [])
    monkeypatch.setattr(tui.backup, "timer_state", lambda: "inactive")
    monkeypatch.setattr(tui, "prompt_input", lambda win, label: "0")
    for h in range(4, 8):
        win = ScreenWin(size=(h, 30), keys=[ord("j"), ord("j"), 10, ord("q")])
        tui.backup_screen(win)
        joined = "\n".join(win.lines())
        assert "error: retention" in joined
        assert not win.overwrites, (h, win.overwrites[:5])


def _perf_env(monkeypatch, tmp_path):
    monkeypatch.setenv("CLONEGRAM_ENV_FILE", str(tmp_path / "env"))
    for name in (
        "CLONEGRAM_TDL_THREADS",
        "CLONEGRAM_TDL_POOL",
        "CLONEGRAM_TDL_DELAY",
        "CLONEGRAM_TDL_LIMIT",
    ):
        monkeypatch.delenv(name, raising=False)
    _no_curses(monkeypatch)


def test_perf_screen_small_heights_rows_and_message(monkeypatch, tmp_path):
    _perf_env(monkeypatch, tmp_path)
    for h in range(4, 9):
        win = ScreenWin(size=(h, 40), keys=[ord("q")])
        tui.perf_screen(win)
        assert "threads" in "\n".join(win.lines())
        assert not win.overwrites, (h, win.overwrites[:5])
    monkeypatch.setattr(
        tui.tuning,
        "write_file",
        lambda _values: (_ for _ in ()).throw(OSError("readonly")),
    )
    for h in range(3, 9):
        win = ScreenWin(size=(h, 40), keys=[ord("s"), ord("q")])
        tui.perf_screen(win)
        joined = "\n".join(win.lines())
        if h >= 4:
            assert "error:" in joined
        assert not win.overwrites, (h, win.overwrites[:5])


def test_choose_scrolls_to_selected_small():
    options = [
        ("a", "Option A"),
        ("b", "Option B"),
        ("c", "Option C"),
        ("d", "Option D"),
    ]
    win = ScreenWin(
        size=(5, 30),
        keys=[curses.KEY_DOWN, curses.KEY_DOWN, curses.KEY_DOWN, curses.KEY_ENTER],
    )
    assert tui.choose(win, "Runtime", options) == "d"
    assert "Option D" in "\n".join(win.lines())


def test_bootstrap_small_keeps_selection_and_error_visible(monkeypatch):
    monkeypatch.setattr(tui, "_bootstrap_preview", lambda *args: {"blocks": 2})
    monkeypatch.setattr(tui.threading, "Thread", ImmediateThread)
    win = ScreenWin(
        size=(5, 40),
        keys=[
            curses.KEY_DOWN,
            curses.KEY_DOWN,
            curses.KEY_DOWN,
            ord("q"),
        ],
    )
    tui.bootstrap_screen(win)
    assert "Preserve" in "\n".join(win.lines())
    assert not win.overwrites
    monkeypatch.setattr(tui, "_bootstrap_preview", lambda *args: {"error": "boom"})
    for size in ((7, 40), (8, 30)):
        win = ScreenWin(size=size, keys=[ord("q")])
        tui.bootstrap_screen(win)
        assert "error: boom" in "\n".join(win.lines())
        assert not win.overwrites, (size, win.overwrites[:5])


def test_prompt_input_multiline_label(monkeypatch):
    _no_curses(monkeypatch)
    win = StrictWin(size=(6, 30), getstr_value=b"y")
    assert tui.prompt_input(win, "first line\nsecond line") == "y"
    drawn = [str(args[2]) for args in win.texts if len(args) >= 3]
    assert any("first line" in text for text in drawn)
    assert any("second line" in text for text in drawn)
    assert all("\n" not in text for text in drawn)


def test_ascii_glyphs_render_has_no_unicode_symbols(monkeypatch):
    ascii_glyphs = {
        "run": "*",
        "stop": "o",
        "pause": "||",
        "arrow": ">",
        "updown": "^v",
        "left": "<",
        "right": ">",
        "sep": "|",
        "dash": "-",
        "ellipsis": "...",
    }
    monkeypatch.setattr(tui, "GLYPHS", ascii_glyphs)
    for tab in range(len(tui.TABS)):
        win = ScreenWin(size=(30, 100))
        tui.draw_ui(win, _main_status(), tab, {}, "full", 0, ["ERROR x", "INFO ok"])
        rendered = "\n".join(win.lines())
        for symbol in ("·", "↑↓", "—", "…"):
            assert symbol not in rendered, (tab, symbol)


def test_draw_ui_small_heights_no_border_overwrites(monkeypatch):
    monkeypatch.setattr(tui, "TOTAL_PARTS", 100)
    monkeypatch.setattr(tui, "TOTAL_BYTES", 1000)
    for h in range(3, 13):
        for w in (30, 40):
            for tab in range(len(tui.TABS)):
                win = ScreenWin(size=(h, w))
                tui.draw_ui(
                    win,
                    _main_status(),
                    tab,
                    {},
                    "full",
                    0,
                    ["ERROR x", "INFO ok"],
                )
                assert not win.overwrites, (h, w, tab, win.overwrites[:5])


def test_dashboard_narrow_keeps_percent(monkeypatch):
    monkeypatch.setattr(tui, "TOTAL_PARTS", 100)
    monkeypatch.setattr(tui, "TOTAL_BYTES", 1000)
    st = _main_status(
        part="sid 123456789012345 part 99",
        tmp="RAM",
        uptime="21h41min",
        done_bytes=100,
    )
    for w in (20, 24, 30):
        win = ScreenWin(size=(10, w))
        tui.draw_ui(win, st, 0, {}, "full", 0, [])
        lines = win.lines()
        assert any("%" in line for line in lines[3:5]), (w, lines)
        assert not win.overwrites


def test_run_action_popen_error_visible_small(monkeypatch):
    _no_curses(monkeypatch)

    def fail(*args, **kwargs):
        raise OSError("boom")

    monkeypatch.setattr(tui.subprocess, "Popen", fail)
    for size in ((3, 30), (4, 30), (8, 30)):
        win = ScreenWin(size=size, keys=[ord("q")])
        assert tui.run_action(win, "status", ["status"]) == 1
        assert "error: failed to run" in "\n".join(win.lines())
        assert not win.overwrites, (size, win.overwrites[:5])


class HungPopen(FakePopen):
    def __init__(self):
        super().__init__(None)
        self.returncode = None
        self.killed = False

    def poll(self):
        return 1

    def wait(self, timeout=None):
        raise tui.subprocess.TimeoutExpired("cmd", timeout)

    def kill(self):
        self.killed = True


def test_run_action_wait_timeout_uses_fallback(monkeypatch):
    _no_curses(monkeypatch)
    proc = HungPopen()
    monkeypatch.setattr(tui.subprocess, "Popen", lambda *a, **k: proc)
    monkeypatch.setattr(tui.time, "sleep", lambda _seconds: None)
    win = ScreenWin(size=(10, 60), keys=[ord("q"), ord("q")])
    assert tui.run_action(win, "status", ["status"]) == 1
    assert proc.killed
    assert "done (exit ?)" in "\n".join(win.lines())


def test_tui_labels_are_english():
    assert [label for label, _ in tui.TABS] == [
        "Dashboard",
        "Worker",
        "System",
        "Settings",
        "Maintenance",
        "Logs",
    ]
    assert [label for label, _ in tui.TAB_ACTIONS["worker"]] == [
        "Start worker",
        "Stop worker",
        "Pause worker",
        "Resume worker",
    ]
    assert [label for label, _ in tui.TAB_ACTIONS["system"]] == [
        "Deploy (runtime/temp)"
    ]
    assert [label for label, _ in tui.TAB_ACTIONS["settings"]] == [
        "Performance (upload)",
        "Bootstrap / blocks",
        "Backup",
    ]
    assert [label for label, _ in tui.TAB_ACTIONS["maintenance"]] == [
        "Verify topic",
        "Repair topic",
        "Deep-verify (SHA-256)",
        "Reset topic",
    ]
    assert "density" in tui.footer("dashboard", "full")
    assert "density" in tui.footer("system", "essential")
    assert "select" in tui.footer("worker", "full")
    assert "d density" in " ".join(tui.help_lines("logs"))
    assert "densidade" not in tui.footer("dashboard", "full")


def test_confirm_uses_english_suffix(monkeypatch):
    seen = []

    def fake_prompt(win, label):
        seen.append(label)
        return "yes"

    monkeypatch.setattr(tui, "prompt_input", fake_prompt)
    assert tui.confirm(None, "Proceed?") is True
    assert seen == ["Proceed? [y/N]"]
    for answer, expected in (
        ("y", True),
        ("yes", True),
        ("Y", True),
        ("YES", True),
        ("n", False),
        ("no", False),
        ("N", False),
        ("NO", False),
        ("s", False),
        ("sim", False),
        ("não", False),
        ("nao", False),
    ):
        monkeypatch.setattr(tui, "prompt_input", lambda win, label, a=answer: a)
        assert tui.confirm(None, "Proceed?") is expected


def test_density_layout_helpers():
    assert tui.is_essential("essential") is True
    assert tui.is_essential("full") is False
    assert tui.log_page_height(6, "full") == 4
    assert tui.log_page_height(6, "essential") == 6
    assert tui.log_page_height(1, "full") == 1
    assert tui.action_list_layout(3, 6, "full") == (4, 4, 3)
    assert tui.action_list_layout(3, 6, "essential") == (3, 6, 2)
    assert tui.system_actions_layout(3, 10, "full") == (11, 1)
    assert tui.system_actions_layout(3, 10, "essential") == (6, 7)
    assert tui.system_actions_layout(3, 4, "essential") == (6, 1)
    assert tui.system_actions_layout(3, 3, "essential") == (None, 0)


def test_dashboard_density_full_vs_essential(monkeypatch):
    monkeypatch.setattr(tui, "TOTAL_PARTS", 10)
    monkeypatch.setattr(tui, "TOTAL_BYTES", 1000)
    st = _main_status(
        done_bytes=100,
        failed=1,
        rate=2.5,
        eta=19.0,
        block_percent=80.0,
        block_overall_percent=21.4,
        block_current_item=2,
        block_items_total=7,
        block_eta="3m48s",
        block_speed="572.90 KB/s",
        block_bytes="480.16 MB",
        block_elapsed="14m18s",
        tail=["tail line"],
    )
    full = ScreenWin(size=(30, 100))
    tui.draw_ui(full, st, 0, {}, "full", 0, [])
    full_text = "\n".join(full.lines())
    for token in (
        "Rate",
        "ETA",
        "Upload",
        "Boot",
        "Linger",
        "item 2/7",
        "tail line",
        "Failures  1",
        "boot enabled",
    ):
        assert token in full_text, token
    ess = ScreenWin(size=(30, 100))
    tui.draw_ui(ess, st, 0, {}, "essential", 0, [])
    ess_text = "\n".join(ess.lines())
    for token in ("Block", "Failures  1", "Part", "RUNNING", "21.4%"):
        assert token in ess_text, token
    for token in (
        "Rate",
        "ETA",
        "Upload",
        "Linger",
        "item 2/7",
        "tail line",
        "boot enabled",
        "linger on",
    ):
        assert token not in ess_text, token
    assert "boot" not in ess.lines()[0]
    assert "linger" not in ess.lines()[0]
    assert not ess.overwrites


def test_dashboard_essential_error_small(monkeypatch):
    monkeypatch.setattr(tui, "TOTAL_PARTS", 10)
    monkeypatch.setattr(tui, "TOTAL_BYTES", 1000)
    win = ScreenWin(size=(8, 30))
    tui.draw_ui(
        win,
        _main_status(error="boom", tail=["tail line"]),
        0,
        {},
        "essential",
        0,
        [],
    )
    text = "\n".join(win.lines())
    assert "ERROR: boom" in text
    assert "tail line" not in text
    assert not win.overwrites


def test_actions_density_borderless_more_rows(monkeypatch):
    monkeypatch.setattr(tui, "TOTAL_PARTS", 10)
    monkeypatch.setattr(tui, "TOTAL_BYTES", 1000)
    full = ScreenWin(size=(8, 30))
    tui.draw_ui(full, _main_status(), 1, {}, "full", 0, [])
    full_text = "\n".join(full.lines())
    assert "Start worker" in full_text
    assert "Resume worker" not in full_text
    assert "#" in full_text
    ess = ScreenWin(size=(8, 30))
    tui.draw_ui(ess, _main_status(), 1, {}, "essential", 0, [])
    ess_text = "\n".join(ess.lines())
    assert "Start worker" in ess_text
    assert "Resume worker" in ess_text
    assert "#" not in ess_text
    assert not ess.overwrites


def test_system_density_and_mouse_target(monkeypatch):
    monkeypatch.setattr(tui, "TOTAL_PARTS", 10)
    monkeypatch.setattr(tui, "TOTAL_BYTES", 1000)
    full = ScreenWin(size=(14, 60))
    tui.draw_ui(full, _main_status(), 2, {}, "full", 0, [])
    full_text = "\n".join(full.lines())
    assert "System" in full_text
    assert "Deploy (runtime/temp)" in full_text
    assert "#" in full_text
    ess = ScreenWin(size=(12, 60))
    tui.draw_ui(ess, _main_status(), 2, {}, "essential", 0, [])
    ess_text = "\n".join(ess.lines())
    assert "Active" in ess_text
    assert "RUNNING" in ess_text
    assert "Boot" in ess_text
    assert "Deploy (runtime/temp)" in ess_text
    assert "#" not in ess_text
    assert not ess.overwrites
    win = FakeWin(size=(10, 60))
    assert tui.mouse_target(2, {}, win, 6, 4, density="essential") == (
        "action",
        0,
    )
    assert tui.mouse_target(2, {}, win, 6, 4, density="full") is None
    assert tui.mouse_target(1, {}, win, 5, 4, density="full") == ("action", 1)
    assert tui.mouse_target(1, {}, win, 5, 4, density="essential") == (
        "action",
        2,
    )


def test_logs_density_page_height(monkeypatch):
    monkeypatch.setattr(tui, "TOTAL_PARTS", 10)
    monkeypatch.setattr(tui, "TOTAL_BYTES", 1000)
    lines = [f"line {i}" for i in range(12)]
    full = ScreenWin(size=(12, 50))
    tui.draw_ui(full, _main_status(), 5, {}, "full", 0, lines)
    full_text = "\n".join(full.lines())
    assert "line 0" in full_text
    assert "line 7" not in full_text
    assert "#" in full_text
    ess = ScreenWin(size=(12, 50))
    tui.draw_ui(ess, _main_status(), 5, {}, "essential", 0, lines)
    ess_text = "\n".join(ess.lines())
    assert "line 0" in ess_text
    assert "line 7" in ess_text
    assert "#" not in ess_text
    assert not ess.overwrites


def test_main_density_global_on_logs_tab(monkeypatch):
    saved = []
    calls = []
    _init_main(
        monkeypatch,
        draw_ui=lambda *a, **k: calls.append(a),
        log_lines=lambda: ["x"],
    )
    monkeypatch.setattr(
        tui.tui_config, "save_density", lambda value: saved.append(value)
    )
    tui.main(FakeWin([ord("6"), ord("d"), ord("q")]))
    assert saved == ["essential"]
    assert any(len(a) > 7 and a[4] == "essential" for a in calls)
    assert any(
        len(a) > 7 and a[4] == "essential" and a[7] == "density: essential"
        for a in calls
    )


def test_main_density_global_all_tabs(monkeypatch):
    for tab in range(len(tui.TABS)):
        saved = []
        calls = []
        _init_main(
            monkeypatch,
            draw_ui=lambda *a, **k: calls.append(a),
            log_lines=lambda: ["x"],
        )
        monkeypatch.setattr(
            tui.tui_config,
            "save_density",
            lambda value, saved=saved: saved.append(value),
        )
        tui.main(FakeWin([ord("1") + tab, ord("d"), ord("q")]))
        assert saved == ["essential"], tab
        assert any(
            len(a) > 7
            and a[2] == tab
            and a[4] == "essential"
            and a[7] == "density: essential"
            for a in calls
        ), tab


def test_main_follow_stays_at_bottom_after_density_toggle(monkeypatch):
    calls = []
    lines = [f"line {i}" for i in range(60)]
    _init_main(
        monkeypatch,
        draw_ui=lambda *a, **k: calls.append(a),
        log_lines=lambda: list(lines),
    )
    monkeypatch.setattr(tui.tui_config, "load_density", lambda: "essential")
    monkeypatch.setattr(tui.tui_config, "save_density", lambda value: value)
    tui.main(FakeWin([ord("6"), ord("f"), ord("d"), ord("q")]))
    full_follow = [
        a
        for a in calls
        if len(a) > 11 and a[2] == 5 and a[4] == "full" and a[11] is True
    ]
    assert full_follow
    expected_top = len(lines) - tui.log_page_height(26, "full")
    assert full_follow[-1][5] == expected_top


def test_tuning_error_en_and_bootstrap_error_prefix():
    assert "invalid" in tui.tuning_error_en("threads", "abc")
    assert "out of 1..16" in tui.tuning_error_en("threads", "99")
    assert "200ms" in tui.tuning_error_en("delay", "bad")


def test_modal_density_size_matrix_no_overwrites(monkeypatch, tmp_path):
    _perf_env(monkeypatch, tmp_path)
    settings = {
        "dir": "/tmp/backups",
        "enabled": False,
        "keep": 14,
        "include_raw": True,
    }
    monkeypatch.setattr(tui.backup, "load_settings", lambda: dict(settings))
    monkeypatch.setattr(tui.backup, "list_backups", lambda settings=None: [])
    monkeypatch.setattr(tui.backup, "timer_state", lambda: "inactive")
    monkeypatch.setattr(
        tui, "_bootstrap_preview", lambda *args: {"blocks": 2, "topics": 1}
    )
    monkeypatch.setattr(tui.threading, "Thread", ImmediateThread)
    monkeypatch.setattr(tui.subprocess, "Popen", lambda *a, **k: FakePopen(0))
    _no_curses(monkeypatch)
    sizes = ((8, 30), (10, 40), (24, 80), (40, 120))
    for density in ("full", "essential"):
        for size in sizes:
            win = ScreenWin(size=size, keys=[ord("q")])
            tui.perf_screen(win, density=density)
            assert not win.overwrites, ("perf", density, size, win.overwrites[:3])
            win = ScreenWin(size=size, keys=[ord("q")])
            tui.backup_screen(win, density=density)
            assert not win.overwrites, ("backup", density, size, win.overwrites[:3])
            win = ScreenWin(size=size, keys=[ord("q")])
            tui.bootstrap_screen(win, density=density)
            assert not win.overwrites, ("bootstrap", density, size, win.overwrites[:3])
            win = ScreenWin(size=size, keys=[ord("q")])
            tui.choose(win, "Runtime", [("a", "Option A")], density=density)
            assert not win.overwrites, ("choose", density, size, win.overwrites[:3])
            win = ScreenWin(size=size, keys=[ord("q"), ord("q")])
            tui.run_action(win, "status", ["status"], density=density)
            assert not win.overwrites, ("action", density, size, win.overwrites[:3])


def test_modal_density_essential(monkeypatch, tmp_path):
    _perf_env(monkeypatch, tmp_path)
    perf = ScreenWin(size=(8, 40), keys=[ord("q")])
    tui.perf_screen(perf, density="essential")
    perf_text = "\n".join(perf.lines())
    assert "threads" in perf_text
    assert "config:" not in perf_text
    settings = {
        "dir": "/tmp/backups",
        "enabled": False,
        "keep": 14,
        "include_raw": True,
    }
    monkeypatch.setattr(tui.backup, "load_settings", lambda: dict(settings))
    monkeypatch.setattr(tui.backup, "list_backups", lambda settings=None: [])
    monkeypatch.setattr(tui.backup, "timer_state", lambda: "inactive")
    backup = ScreenWin(size=(12, 80), keys=[ord("q")])
    tui.backup_screen(backup, density="essential")
    backup_text = "\n".join(backup.lines())
    assert "Target" in backup_text
    assert "timer:" not in backup_text
    monkeypatch.setattr(
        tui,
        "_bootstrap_preview",
        lambda *args: {
            "size_human": "2 GiB",
            "blocks": 2,
            "topics": 1,
            "min": 100,
            "median": 200,
            "max": 300,
        },
    )
    monkeypatch.setattr(tui.threading, "Thread", ImmediateThread)
    bootstrap = ScreenWin(size=(10, 60), keys=[ord("q")])
    tui.bootstrap_screen(bootstrap, density="essential")
    bootstrap_text = "\n".join(bootstrap.lines())
    assert "Preview:" in bootstrap_text
    assert "median" not in bootstrap_text
    assert "Split" in bootstrap.lines()[1]
    choose = ScreenWin(size=(6, 30), keys=[ord("q")])
    assert (
        tui.choose(choose, "Runtime", [("a", "Option A")], density="essential") is None
    )
    assert "Option A" in choose.lines()[1]
    assert tui.action_layout(8, "full")[:2] == (2, 4)
    assert tui.action_layout(8, "essential")[:2] == (1, 5)
