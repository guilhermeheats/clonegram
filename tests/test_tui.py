import curses
import os

import pytest

from tgclone import tui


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
    }
    data.update(overrides)
    return data


def test_get_status_exposes_paused(monkeypatch):
    monkeypatch.setattr(
        tui,
        "collect_status",
        lambda: _status(paused=True, tmp="ram", last="linha"),
    )
    status = tui.get_status()
    assert status["paused"] is True
    assert status["tmp"] == "RAM"
    assert status["tail"] == ["linha"]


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
    path.write_text("invalido", encoding="utf-8")
    monkeypatch.setattr(tui, "MANIFEST", str(path))
    tui.load_totals()
    assert tui.TOTAL_PARTS == 0
    assert tui.TOTAL_BYTES == 0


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


def test_current_log_none(tmp_path, monkeypatch):
    monkeypatch.setattr(tui, "LOG", str(tmp_path / "missing.log"))
    monkeypatch.setattr(tui.paths, "LOG_DIR", str(tmp_path / "missing-dir"))
    assert tui.current_log() is None


def test_pager(tmp_path, monkeypatch):
    path = tmp_path / "log"
    path.write_text("a\nb\nc\n", encoding="utf-8")
    monkeypatch.setattr(tui, "current_log", lambda: str(path))
    win = FakeWin([ord("j"), curses.KEY_NPAGE, ord("q")])
    tui.pager(win)
    assert win.timeouts[-1] == 1000


def test_prompt_input_and_confirm(monkeypatch):
    _no_curses(monkeypatch)
    win = FakeWin(getstr_value=b" 42 ")
    assert tui.prompt_input(win, "sid") == "42"
    monkeypatch.setattr(tui, "prompt_input", lambda win, label: "s")
    assert tui.confirm(win, "ok?") is True
    monkeypatch.setattr(tui, "prompt_input", lambda win, label: "n")
    assert tui.confirm(win, "ok?") is False


def test_choose_enter_and_cancel():
    options = [("a", "A"), ("b", "B")]
    win = FakeWin([ord("j"), 10])
    assert tui.choose(win, "escolha", options) == "b"
    win = FakeWin([ord("q")])
    assert tui.choose(win, "escolha", options) is None


def test_draw_main_states(monkeypatch):
    monkeypatch.setattr(tui, "TOTAL_PARTS", 2)
    monkeypatch.setattr(tui, "TOTAL_BYTES", 100)
    for state in ("running", "paused", "stopped"):
        st = {
            "running": state != "stopped",
            "paused": state == "paused",
            "pid": 1,
            "uptime": "1h",
            "part": "sid 1 parte 1",
            "tmp": "RAM",
            "done": 1,
            "done_bytes": 50,
            "failed": 0,
            "tail": ["linha"],
        }
        win = FakeWin()
        tui.draw_main(win, st, 0)
        text = " ".join(str(item) for args in win.texts for item in args)
        assert "Worker:" in text
    small = FakeWin(size=(10, 20))
    tui.draw_main(small, st, 0)


def test_header_and_box_small():
    win = FakeWin(size=(5, 10))
    tui.header(win, "t")
    tui.box(win, 0, 0, 1, 3, "")


def test_run_selected_simple_actions(monkeypatch):
    seen = []
    monkeypatch.setattr(tui, "run_action", lambda win, title, argv: seen.append(argv))
    for key in ("start", "stop", "pause", "resume"):
        assert tui.run_selected(None, key) is True
    assert seen == [["start"], ["stop"], ["pause"], ["resume"]]
    assert tui.run_selected(None, "quit") is False


def test_run_selected_log(monkeypatch):
    seen = []
    monkeypatch.setattr(tui, "pager", lambda win: seen.append(True))
    assert tui.run_selected(None, "log") is True
    assert seen == [True]


def test_run_selected_deploy(monkeypatch):
    seen = []
    answers = iter(["docker", "disk"])
    monkeypatch.setattr(tui, "choose", lambda win, title, opts: next(answers))
    monkeypatch.setattr(tui, "confirm", lambda win, msg: True)
    monkeypatch.setattr(tui, "run_action", lambda win, title, argv: seen.append(argv))
    tui.run_selected(None, "deploy")
    assert seen == [["deploy", "--runtime", "docker", "--tmp-mode", "disk", "--yes"]]


def test_run_selected_deploy_cancel(monkeypatch):
    seen = []
    monkeypatch.setattr(tui, "choose", lambda win, title, opts: None)
    monkeypatch.setattr(tui, "run_action", lambda win, title, argv: seen.append(argv))
    tui.run_selected(None, "deploy")
    assert seen == []


def test_run_selected_bootstrap_no_split(monkeypatch):
    seen = []
    monkeypatch.setattr(tui, "confirm", lambda win, msg: False)
    monkeypatch.setattr(tui, "run_action", lambda win, title, argv: seen.append(argv))
    tui.run_selected(None, "bootstrap")
    assert seen == [["bootstrap", "--no-split"]]


def test_run_selected_bootstrap_invalid_size(monkeypatch):
    seen = []
    monkeypatch.setattr(tui, "confirm", lambda win, msg: True)
    monkeypatch.setattr(tui, "prompt_input", lambda win, label: "x")
    monkeypatch.setattr(tui, "run_action", lambda win, title, argv: seen.append(argv))
    tui.run_selected(None, "bootstrap")
    assert seen == []


def test_run_selected_deep(monkeypatch):
    seen = []
    monkeypatch.setattr(tui, "confirm", lambda win, msg: True)
    monkeypatch.setattr(tui, "prompt_input", lambda win, label: "123")
    monkeypatch.setattr(tui, "run_action", lambda win, title, argv: seen.append(argv))
    tui.run_selected(None, "deep")
    assert seen == [["deep-verify", "123", "-y"]]


def test_bootstrap_action_passes_split(monkeypatch):
    seen = []
    answers = iter(["2", "500"])
    monkeypatch.setattr(tui, "run_action", lambda win, title, argv: seen.append(argv))
    monkeypatch.setattr(tui, "confirm", lambda win, msg: True)
    monkeypatch.setattr(tui, "prompt_input", lambda win, label: next(answers))
    tui.run_selected(None, "bootstrap")
    assert seen == [["bootstrap", "--split", "--block-gb", "2", "--block-mb", "500"]]


def test_repair_action_does_not_force_extras(monkeypatch):
    seen = []
    answers = iter([True, False])
    monkeypatch.setattr(tui, "run_action", lambda win, title, argv: seen.append(argv))
    monkeypatch.setattr(tui, "confirm", lambda win, msg: next(answers))
    monkeypatch.setattr(tui, "prompt_input", lambda win, label: "42")
    tui.run_selected(None, "repair")
    assert seen == [["repair-topic", "42", "-y"]]


def test_repair_action_can_force_extras(monkeypatch):
    seen = []
    answers = iter([True, True])
    monkeypatch.setattr(tui, "run_action", lambda win, title, argv: seen.append(argv))
    monkeypatch.setattr(tui, "confirm", lambda win, msg: next(answers))
    monkeypatch.setattr(tui, "prompt_input", lambda win, label: "42")
    tui.run_selected(None, "repair")
    assert seen == [["repair-topic", "42", "-y", "--force-extras"]]


def test_verify_action_passes_sid(monkeypatch):
    seen = []
    monkeypatch.setattr(tui, "run_action", lambda win, title, argv: seen.append(argv))
    monkeypatch.setattr(tui, "prompt_input", lambda win, label: "42")
    tui.run_selected(None, "verify")
    assert seen == [["verify-topic", "42"]]


def test_reset_action(monkeypatch):
    seen = []
    monkeypatch.setattr(tui, "confirm", lambda win, msg: True)
    monkeypatch.setattr(tui, "prompt_input", lambda win, label: "42")
    monkeypatch.setattr(tui, "run_action", lambda win, title, argv: seen.append(argv))
    tui.run_selected(None, "reset")
    assert seen == [["reset-topic", "42", "-y"]]


def test_run_selected_invalid_sid(monkeypatch):
    seen = []
    monkeypatch.setattr(tui, "prompt_input", lambda win, label: "x")
    monkeypatch.setattr(tui, "run_action", lambda win, title, argv: seen.append(argv))
    tui.run_selected(None, "verify")
    assert seen == []


def test_run_action_exception(monkeypatch):
    monkeypatch.setattr(
        tui.subprocess,
        "Popen",
        lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("falha")),
    )
    win = FakeWin([ord("q")])
    tui.run_action(win, "ação", ["status"])


def test_run_action_success(monkeypatch):
    class FakePopen:
        def __init__(self, *args, **kwargs):
            self.stdout = ["linha 1\n", "linha 2\n"]
            self.returncode = 0

        def poll(self):
            return 0

        def wait(self, timeout=None):
            return 0

        def terminate(self):
            pass

        def kill(self):
            pass

    monkeypatch.setattr(tui.subprocess, "Popen", FakePopen)
    win = FakeWin([ord("q"), ord("q")])
    tui.run_action(win, "ação", ["status"])


def test_main_navigation_and_exit(monkeypatch):
    monkeypatch.setattr(tui, "collect_status", lambda: _status())
    monkeypatch.setattr(tui, "load_totals", lambda: None)
    monkeypatch.setattr(tui.curses, "curs_set", lambda _value: None)
    monkeypatch.setattr(tui.curses, "use_default_colors", lambda: None)
    monkeypatch.setattr(tui.curses, "init_pair", lambda *_args: None)
    win = FakeWin([ord("j"), ord("k"), ord("r"), ord("q")])
    tui.main(win)


def test_run_wraps_curses(monkeypatch):
    monkeypatch.setattr(tui, "collect_status", lambda: _status())
    monkeypatch.setattr(tui, "load_totals", lambda: None)
    monkeypatch.setattr(tui.curses, "curs_set", lambda _value: None)
    monkeypatch.setattr(tui.curses, "use_default_colors", lambda: None)
    monkeypatch.setattr(tui.curses, "init_pair", lambda *_args: None)
    monkeypatch.setattr(tui.curses, "wrapper", lambda fn: fn(FakeWin([ord("q")])))
    assert tui.run() == 0


def test_actions_include_perf():
    assert ("Performance (upload)", "perf") in tui.ACTIONS


def test_perf_rows():
    rows = tui.perf_rows({"threads": 16, "pool": 16, "delay": "200ms", "limit": 2})
    assert rows == [
        ("threads", "16", "1..16"),
        ("pool", "16", "1..64"),
        ("delay", "200ms", "0/200ms/1s"),
        ("limit", "2", "1..8"),
    ]


def test_run_selected_perf(monkeypatch):
    seen = []
    monkeypatch.setattr(tui, "perf_screen", lambda win: seen.append(True))
    assert tui.run_selected(None, "perf") is True
    assert seen == [True]


def test_perf_screen_edit_save_restart(tmp_path, monkeypatch):
    monkeypatch.setenv("TGCLONE_ENV_FILE", str(tmp_path / "env"))
    for name in (
        "TGCLONE_TDL_THREADS",
        "TGCLONE_TDL_POOL",
        "TGCLONE_TDL_DELAY",
        "TGCLONE_TDL_LIMIT",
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
