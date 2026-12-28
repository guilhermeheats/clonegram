#!/usr/bin/env python3
import curses
import json
import locale
import os
import queue
import signal
import subprocess
import sys
import threading
import time
from collections import deque

from . import __version__ as VERSION
from . import (
    backup,
    deploy,
    logview,
    paths,
    progress,
    service,
    sizes,
    tui_config,
    tuning,
)
from .cli import collect_status

locale.setlocale(locale.LC_ALL, "")

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ACTION = [sys.executable, "-m", "clonegram"]
BASE = paths.BASE
MANIFEST = paths.MANIFEST
LOG = paths.LOG
PAUSING_COMMANDS = {
    "bootstrap",
    "verify-topic",
    "repair-topic",
    "deep-verify",
    "reset-topic",
    "retry",
}

TABS = [
    ("Dashboard", "dashboard"),
    ("Worker", "worker"),
    ("System", "system"),
    ("Settings", "settings"),
    ("Maintenance", "maintenance"),
    ("Logs", "logs"),
]

TAB_ACTIONS = {
    "worker": [
        ("Start worker", "start"),
        ("Stop worker", "stop"),
        ("Pause worker", "pause"),
        ("Resume worker", "resume"),
    ],
    "system": [
        ("Deploy (runtime/temp)", "deploy"),
    ],
    "settings": [
        ("Performance (upload)", "perf"),
        ("Bootstrap / blocks", "bootstrap"),
        ("Backup", "backup"),
    ],
    "maintenance": [
        ("Verify topic", "verify"),
        ("Repair topic", "repair"),
        ("Deep-verify (SHA-256)", "deep"),
        ("Reset topic", "reset"),
    ],
}

BOOT_LABELS_EN = {
    "enabled": "enabled",
    "enabled-runtime": "enabled (runtime)",
    "disabled": "disabled",
    "masked": "masked",
    "masked-runtime": "masked (runtime)",
    "static": "static",
    "not-found": "not found",
    "unknown": "?",
}

DEPLOY_MODE_LABELS_EN = {
    "auto": "hybrid (RAM when it fits, else disk)",
    "tmpfs": "tmpfs (RAM, fails if it doesn't fit)",
    "disk": "disk",
}


def boot_label_en(state):
    return BOOT_LABELS_EN.get(state, state)


def detect_glyphs():
    encoding = (locale.getpreferredencoding(False) or "").upper()
    if "UTF-8" in encoding or "UTF8" in encoding:
        return {
            "run": "●",
            "stop": "○",
            "pause": "⏸",
            "arrow": "▸",
            "updown": "↑↓",
            "left": "‹",
            "right": "›",
            "sep": "·",
            "dash": "—",
            "ellipsis": "…",
        }
    return {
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


GLYPHS = detect_glyphs()

TOTAL_PARTS = 0
TOTAL_BYTES = 0


def read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def human(n):
    n = float(n or 0)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if n < 1024 or unit == "TiB":
            return f"{n:.2f} {unit}"
        n /= 1024


def load_totals():
    global TOTAL_PARTS, TOTAL_BYTES
    m = read_json(MANIFEST) or []
    TOTAL_PARTS = len(m)
    TOTAL_BYTES = sum(p.get("bytes", 0) for p in m)


def tail_lines(n=3):
    path = current_log()
    if not path:
        return []
    try:
        return logview.read_lines(path, limit=n)
    except OSError:
        return []


def _error_status(error):
    return {
        "running": False,
        "paused": False,
        "pid": "",
        "uptime": "",
        "part": "",
        "tmp": "",
        "block_percent": None,
        "block_overall_percent": None,
        "block_items_done": None,
        "block_items_total": None,
        "block_current_item": None,
        "block_eta": "",
        "block_speed": "",
        "block_bytes": "",
        "block_elapsed": "",
        "done": 0,
        "done_bytes": 0,
        "failed": 0,
        "tune": "",
        "tune_running": "",
        "rate": 0,
        "eta": 0,
        "boot": "unknown",
        "linger": None,
        "worker_state": "",
        "tail": [],
        "error": error,
    }


def get_status():
    try:
        st = collect_status()
    except (SystemExit, Exception) as exc:
        return _error_status(str(exc) or exc.__class__.__name__)
    part = f"sid {st['sid']} part {st['part']}" if st["sid"] else ""
    return {
        "running": st["running"],
        "paused": st.get("paused", False),
        "pid": st["pid"],
        "uptime": st["uptime"],
        "part": part,
        "tmp": {"ram": "RAM", "disk": "disk"}.get(st["tmp"], st["tmp"]),
        "block_percent": st.get("block_percent"),
        "block_overall_percent": st.get("block_overall_percent"),
        "block_items_done": st.get("block_items_done"),
        "block_items_total": st.get("block_items_total"),
        "block_current_item": st.get("block_current_item"),
        "block_eta": st.get("block_eta", ""),
        "block_speed": st.get("block_speed", ""),
        "block_bytes": st.get("block_bytes", ""),
        "block_elapsed": st.get("block_elapsed", ""),
        "done": st["done_parts"],
        "done_bytes": st["done_bytes"],
        "failed": st["failed_parts"],
        "tune": st.get("tune", ""),
        "tune_running": st.get("tune_running", ""),
        "rate": st.get("rate_mbps", 0),
        "eta": st.get("eta_hours", 0),
        "boot": st.get("boot", "unknown"),
        "linger": st.get("linger"),
        "worker_state": st.get("worker_state", ""),
        "tail": tail_lines() or ([st["last"]] if st["last"] else []),
        "error": st.get("error", ""),
    }


def cp(pair):
    if THEME == "mono":
        return 0
    try:
        return curses.color_pair(pair)
    except Exception:
        return 0


THEME = "dark"
THEME_COLORS = {
    "dark": {
        1: curses.COLOR_GREEN,
        2: curses.COLOR_RED,
        3: curses.COLOR_YELLOW,
        4: curses.COLOR_CYAN,
    },
    "light": {
        1: curses.COLOR_GREEN,
        2: curses.COLOR_RED,
        3: curses.COLOR_MAGENTA,
        4: curses.COLOR_BLUE,
    },
    "mono": {},
}


def set_theme(theme):
    global THEME
    THEME = theme if theme in THEME_COLORS else "dark"
    try:
        curses.use_default_colors()
        if THEME == "mono":
            for pair in range(1, 5):
                curses.init_pair(pair, -1, -1)
        else:
            for pair, color in THEME_COLORS[THEME].items():
                curses.init_pair(pair, color, -1)
    except curses.error:
        pass
    return THEME


def screen_size(win):
    try:
        h, w = win.getmaxyx()
    except curses.error:
        return 0, 0
    return max(0, h), max(0, w)


def safe_addstr(win, y, x, text, attr=0):
    h, w = screen_size(win)
    if h == 0 or w == 0 or y < 0 or x < 0 or y >= h or x >= w:
        return False
    limit = (w - x - 1) if y == h - 1 else (w - x)
    if limit <= 0:
        return False
    try:
        win.addstr(y, x, text[:limit], attr)
        return True
    except curses.error:
        return False


def safe_addch(win, y, x, ch):
    h, w = screen_size(win)
    if y < 0 or x < 0 or y >= h or x >= w or (y == h - 1 and x == w - 1):
        return
    try:
        win.addch(y, x, ch)
    except curses.error:
        pass


def safe_hline(win, y, x, ch, n):
    h, w = screen_size(win)
    if n <= 0 or x < 0 or y < 0 or y >= h:
        return
    n = min(n, w - x - (1 if y == h - 1 else 0))
    if n <= 0:
        return
    try:
        win.hline(y, x, ch, n)
    except curses.error:
        pass


def safe_vline(win, y, x, ch, n):
    h, w = screen_size(win)
    if n <= 0 or x < 0 or x >= w or y < 0 or y >= h:
        return
    n = min(n, h - y)
    try:
        win.vline(y, x, ch, n)
    except curses.error:
        pass


def header(win, text):
    h, w = screen_size(win)
    if w <= 1:
        return
    safe_addstr(win, 0, 0, (" " + text).ljust(w - 1), curses.A_REVERSE)


def screen_header(win, title):
    header(win, f"CloneGram v{VERSION}  {GLYPHS['sep']}  {title}")


def box(win, y, x, h, w, title):
    sh, sw = screen_size(win)
    if h < 2 or w < 4 or y < 0 or x < 0 or y + h > sh or x + w > sw:
        return
    color = cp(4)
    try:
        win.attron(color)
        safe_hline(win, y, x, curses.ACS_HLINE, w)
        safe_hline(win, y + h - 1, x, curses.ACS_HLINE, w)
        safe_vline(win, y, x, curses.ACS_VLINE, h)
        safe_vline(win, y, x + w - 1, curses.ACS_VLINE, h)
        safe_addch(win, y, x, curses.ACS_ULCORNER)
        safe_addch(win, y, x + w - 1, curses.ACS_URCORNER)
        safe_addch(win, y + h - 1, x, curses.ACS_LLCORNER)
        safe_addch(win, y + h - 1, x + w - 1, curses.ACS_LRCORNER)
        if title:
            safe_addstr(win, y, x + 2, f" {title} "[: max(0, w - 5)])
    finally:
        try:
            win.attroff(color)
        except curses.error:
            pass


def tab_layout(h):
    if h < 6:
        return {"tabs": 0, "content": (1, max(0, h - 2))}
    return {"tabs": 1, "content": (3, max(0, h - 4))}


def action_window(sel, visible, total):
    if visible <= 0 or total <= 0:
        return 0, 0
    visible = min(visible, total)
    start = min(max(0, sel - visible + 1), max(0, total - visible))
    return start, visible


def tab_spans(w):
    labels = [label for label, _ in TABS]
    total = sum(len(label) + 2 for label in labels) + len(labels) - 1
    if total > w - 2:
        return []
    spans = []
    x = 1
    for i, label in enumerate(labels):
        part = f" {label} "
        spans.append((x, x + len(part) - 1, i))
        x += len(part) + 1
    return spans


def draw_tabs(win, active, y, w):
    labels = [label for label, _ in TABS]
    spans = tab_spans(w)
    if not spans:
        text = (
            f"{GLYPHS['left']} {labels[active]} {GLYPHS['right']} "
            f"{active + 1}/{len(labels)}"
        )
        safe_addstr(win, y, 1, text, curses.A_REVERSE | curses.A_BOLD)
        return
    for x, _end, i in spans:
        part = f" {labels[i]} "
        attr = curses.A_REVERSE | curses.A_BOLD if i == active else curses.A_DIM
        safe_addstr(win, y, x, part, attr)


def worker_state(st):
    state = st.get("worker_state", "")
    if not st["running"] and state == "complete":
        return "COMPLETE", cp(1) | curses.A_BOLD, GLYPHS["stop"]
    if not st["running"] and state == "failed_exhausted":
        return "BLOCKED", cp(2) | curses.A_BOLD, GLYPHS["pause"]
    if st["running"] and st.get("paused"):
        return "PAUSED", cp(3) | curses.A_BOLD, GLYPHS["pause"]
    if st["running"]:
        return "RUNNING", cp(1) | curses.A_BOLD, GLYPHS["run"]
    return "STOPPED", cp(2) | curses.A_BOLD, GLYPHS["stop"]


def is_essential(density):
    return density == "essential"


def log_page_height(content_h, density):
    if is_essential(density):
        return max(1, content_h)
    return max(1, content_h - 2)


def action_list_layout(y, content_h, density):
    if is_essential(density):
        return y, max(0, content_h), 2
    return y + 1, max(0, content_h - 2), 3


def system_actions_layout(y, content_h, density):
    if is_essential(density):
        if content_h > 3:
            return y + 3, content_h - 3
        return None, 0
    if content_h > 8:
        return y + 8, content_h - 9
    return None, 0


def format_eta(hours):
    if not hours:
        return GLYPHS["dash"]
    if hours >= 48:
        return f"~{hours / 24:.1f}d"
    return f"~{hours:.0f}h"


def draw_dashboard(win, st, density, y, h, w):
    status, attr, glyph = worker_state(st)
    uptime = f" for {st['uptime']}" if st.get("uptime") else ""
    error = st.get("error", "")
    limit = y + h - (1 if error else 0)
    essential = is_essential(density)
    sep = GLYPHS["sep"]

    def put(row, text, row_attr=0):
        if row < limit:
            safe_addstr(win, row, 2, text, row_attr)

    status_line = f"{glyph} {status}{uptime}"
    put(y, status_line, attr)

    pct = (st["done_bytes"] / TOTAL_BYTES * 100) if TOTAL_BYTES else 0
    pct_text = f"{pct:5.2f}%"
    pct_on_part = False
    if w >= 70:
        barw = max(10, min(30, w - 48))
        filled = int(pct / 100 * barw)
        bar = f"[{'#' * filled}{'-' * (barw - filled)}] {pct:5.2f}%"
        bar_x = max(2 + len(status_line) + 1, w - len(bar) - 3)
        if y < limit and bar_x + len(bar) <= w:
            safe_addstr(win, y, bar_x, bar)
        else:
            pct_on_part = True
    elif 2 + len(status_line) + 2 + len(pct_text) <= w:
        if y < limit:
            safe_addstr(win, y, w - len(pct_text) - 2, pct_text)
    else:
        pct_on_part = True

    part = st["part"] or "-"
    tmp = f" {sep} {st['tmp']}" if st["tmp"] else ""
    if pct_on_part:
        part_line = f"Part    {pct_text}  {part}{tmp}"
    else:
        part_line = f"Part    {part}{tmp}"
    put(y + 1, part_line)

    row = y + 2
    block_pct = st.get("block_percent")
    min_height = 4 if essential else 5 + (1 if w < 60 else 0)
    if block_pct is not None and h >= min_height:
        bar_width = max(8, min(20, w - 34))
        overall = st.get("block_overall_percent")
        shown_pct = overall if overall is not None else block_pct
        line = f"Block   {progress.bar(shown_pct, bar_width)} {shown_pct:5.1f}%"
        if not essential:
            if st.get("block_current_item") and st.get("block_items_total"):
                line += (
                    f" {sep} item {st['block_current_item']}/{st['block_items_total']}"
                )
            if st.get("block_eta"):
                line += f" {sep} ~{st['block_eta']}"
            if st.get("block_speed"):
                line += f" {sep} {st['block_speed']}"
            extra_block = [
                value
                for value in (st.get("block_bytes"), st.get("block_elapsed"))
                if value
            ]
            if extra_block:
                line += f" {sep} " + " / ".join(extra_block)
        put(row, line, cp(4))
        row += 1

    if not essential:
        put(row, f"Rate    {st['rate']:.2f} MB/s (last 10)")
        eta = f"ETA     {format_eta(st['eta'])}"
        offset = 0
        if w >= 60:
            if row < limit:
                safe_addstr(win, row, max(2, w - len(eta) - 3), eta)
        else:
            put(row + 1, eta)
            offset = 1
        boot = boot_label_en(st.get("boot", "unknown"))
        linger = (
            "ON" if st.get("linger") else "OFF" if st.get("linger") is False else "?"
        )
        line = (
            f"Failures  {st['failed']} {sep} Upload {st['tune'] or '-'} {sep} "
            f"Boot {boot} {sep} Linger {linger}"
        )
        put(row + 1 + offset, line, cp(2) if st["failed"] else 0)
        tail_y = row + 3 + offset
        if h > tail_y - y + 1:
            if tail_y - 1 < limit:
                safe_hline(win, tail_y - 1, 1, curses.ACS_HLINE, w - 2)
            room = max(0, h - (tail_y - y) - 1 - (1 if error else 0))
            for i, line in enumerate(st["tail"][:room]):
                if tail_y + i < limit:
                    safe_addstr(win, tail_y + i, 2, line, curses.A_DIM)
    else:
        put(row, f"Failures  {st['failed']}", cp(2) if st["failed"] else 0)

    if error and h > 0:
        safe_addstr(win, y + h - 1, 2, f"ERROR: {error}", cp(2) | curses.A_BOLD)


def draw_actions(win, title, actions, sel, y, h, w, density="full"):
    top, visible_h, text_x = action_list_layout(y, h, density)
    if not is_essential(density):
        if h < 3:
            return
        box(win, y, 1, h, w - 2, title)
    elif visible_h <= 0:
        return
    start, visible = action_window(sel, visible_h, len(actions))
    max_len = max(0, w - (4 if is_essential(density) else 5))
    for i in range(visible):
        idx = start + i
        label = actions[idx][0]
        text = f" {GLYPHS['arrow']} {label} " if idx == sel else f"   {label} "
        attr = curses.A_REVERSE if idx == sel else 0
        safe_addstr(win, top + i, text_x, text[:max_len], attr)


def system_state(st):
    boot = str(st.get("boot", "unknown"))
    return {
        "installed": boot not in ("unknown", "not-found"),
        "active": st["running"],
        "enabled": boot,
        "linger": st.get("linger"),
    }


def draw_system(win, st, actions, sel, y, h, w, density="full"):
    if is_essential(density):
        if h < 1:
            return
        for i, (label, value) in enumerate(service_lines(system_state(st))):
            if i >= h:
                break
            text = f"{label:<9} {value}"
            safe_addstr(win, y + i, 2, text[: max(0, w - 4)])
        top, visible_h = system_actions_layout(y, h, density)
        if top is not None and visible_h > 0:
            draw_actions(
                win, "Actions", actions, sel, top, visible_h, w, density=density
            )
        return
    if h < 4:
        return
    box_h = min(7, h)
    box(win, y, 1, box_h, w - 2, "System")
    for i, (label, value) in enumerate(service_lines(system_state(st))):
        if y + 1 + i >= y + box_h - 1:
            break
        text = f"{label:<9} {value}"
        safe_addstr(win, y + 1 + i, 3, text[: max(0, w - 5)])
    hint_y = min(y + 5, y + box_h - 2)
    if hint_y > y + 3:
        hint = (
            f"s start/stop {GLYPHS['sep']} b boot on/off {GLYPHS['sep']} Enter deploy"
        )
        safe_addstr(win, hint_y, 3, hint[: max(0, w - 5)], curses.A_DIM)
    if h > 8:
        draw_actions(win, "Actions", actions, sel, y + 7, h - 7, w, density=density)


def mouse_target(tab, sels, win, my, mx, density="full"):
    h, w = screen_size(win)
    spec = tab_layout(h)
    if spec["tabs"] and my == spec["tabs"]:
        for x0, x1, index in tab_spans(w):
            if x0 <= mx <= x1:
                return ("tab", index)
        return None
    y, content_h = spec["content"]
    tab_key = TABS[tab][1]
    if tab_key not in TAB_ACTIONS:
        return None
    actions = TAB_ACTIONS[tab_key]
    if tab_key == "system":
        top, visible_h = system_actions_layout(y, content_h, density)
        if top is None:
            return None
    else:
        top, visible_h, _text_x = action_list_layout(y, content_h, density)
    if visible_h <= 0:
        return None
    start, visible = action_window(sels.get(tab_key, 0), visible_h, len(actions))
    row = my - top
    if 0 <= row < visible:
        return ("action", start + row)
    return None


def log_lines(limit=2000):
    path = current_log()
    if not path:
        return []
    try:
        return logview.read_lines(path, limit=limit)
    except OSError:
        return []


def log_empty_reason():
    path = current_log()
    if not path or not os.path.exists(path):
        return "no log file found"
    try:
        with open(path, "rb") as handle:
            if not handle.read(1):
                return "log is empty"
    except OSError:
        return "log file unavailable"
    return "log file unavailable"


def filter_log_lines(lines, level):
    if not level:
        return list(lines)
    return [line for line in lines if logview.matches_level(line, level)]


def clamp_log_top(top, count, page):
    page = max(1, page)
    return max(0, min(top, max(0, count - page)))


def log_line_attr(line):
    line_severity = logview.severity(line)
    if line_severity == "error":
        return cp(2) | curses.A_BOLD
    if line_severity == "warn":
        return cp(3) | curses.A_BOLD
    return 0


def find_matches(lines, term):
    term = (term or "").strip().lower()
    if not term:
        return []
    return [i for i, line in enumerate(lines) if term in line.lower()]


def draw_logs(
    win, lines, top, y, h, w, search="", current=None, empty_message="", density="full"
):
    essential = is_essential(density)
    if essential:
        if h < 1:
            return
        lines_y = y
        visible = max(0, h)
        marker_x = 1
        line_x = 2
        max_text = max(0, w - 4)
    else:
        if h < 3:
            return
        box(win, y, 1, h, w - 2, "Log")
        lines_y = y + 1
        visible = max(0, h - 2)
        marker_x = 2
        line_x = 3
        max_text = max(0, w - 5)
    if not lines:
        safe_addstr(win, lines_y, line_x, empty_message or "no log lines", cp(3))
        return
    top = clamp_log_top(top, len(lines), visible)
    needle = (search or "").casefold()
    for i, line in enumerate(lines[top : top + visible]):
        line_severity = logview.severity(line)
        attr = log_line_attr(line)
        if needle and needle in line.casefold():
            attr = curses.A_REVERSE if i + top == current else cp(3) | curses.A_BOLD
        marker = {"error": "!", "warn": "~"}.get(line_severity, " ")
        safe_addstr(win, lines_y + i, marker_x, marker, attr)
        safe_addstr(win, lines_y + i, line_x, line[:max_text], attr)


HELP_TAB_LINES = {
    "dashboard": ["Dashboard: d density, t theme, l logs, r reload"],
    "worker": ["Worker: Up/Down select, Enter run"],
    "system": ["System: Up/Down select, Enter deploy", "s start/stop, b boot on/off"],
    "settings": ["Settings: Up/Down select, Enter open"],
    "maintenance": ["Maintenance: Up/Down select, Enter run"],
    "logs": [
        "Logs: Up/Down/PgUp/PgDn/g/G scroll",
        "/ search, n/N matches, Esc clear",
        "e errors, w warnings, f follow, r reload",
    ],
}


def help_lines(tab_key):
    return list(HELP_TAB_LINES.get(tab_key, [])) + [
        "d density switch (full/essential)",
        "Tab/Shift+Tab/1..6 switch tabs",
        "q quit   ? close help",
    ]


def help_overlay(win, tab_key):
    win.timeout(-1)
    try:
        while True:
            win.erase()
            screen_header(win, "Help")
            h, w = screen_size(win)
            for i, line in enumerate(help_lines(tab_key)):
                if 2 + i >= h - 1:
                    break
                safe_addstr(win, 2 + i, 2, line[: max(0, w - 4)])
            if h > 0 and w > 1:
                safe_addstr(
                    win,
                    h - 1,
                    0,
                    " ? / Esc / q close ",
                    curses.A_REVERSE,
                )
            win.refresh()
            ch = win.getch()
            if ch == curses.KEY_RESIZE:
                continue
            if ch in (ord("?"), ord("q"), 27):
                break
    finally:
        win.timeout(1000)


def footer(tab_key, density):
    if tab_key == "dashboard":
        return (
            f" d density ({density})  t theme ({THEME})  l logs  r reload  "
            "? help  q quit "
        )
    if tab_key == "system":
        return (
            f" {GLYPHS['updown']} select  Enter deploy  s start/stop  "
            "b boot  d density  ? help  q quit "
        )
    return (
        f" {GLYPHS['updown']} select  Enter run  d density  Tab tabs  ? help  q quit "
    )


def draw_ui(
    win,
    st,
    tab,
    sels,
    density,
    log_top,
    lines,
    toast="",
    search="",
    current_match=None,
    filter_level="",
    follow=False,
    empty_message="",
):
    win.erase()
    h, w = screen_size(win)
    if h <= 0 or w <= 0:
        return
    status, _, _ = worker_state(st)
    linger = "on" if st.get("linger") else "off" if st.get("linger") is False else "?"
    sep = GLYPHS["sep"]
    if is_essential(density):
        header(win, f"CloneGram v{VERSION}  {sep}  {status.lower()}")
    else:
        boot = boot_label_en(st.get("boot", "unknown"))
        header(
            win,
            f"CloneGram v{VERSION}  {sep}  {status.lower()}  {sep}  "
            f"boot {boot}  {sep}  linger {linger}",
        )
    if h < 3:
        safe_addstr(win, h - 1, 0, " q quit ", curses.A_REVERSE)
        win.refresh()
        return

    spec = tab_layout(h)
    if spec["tabs"]:
        draw_tabs(win, tab, spec["tabs"], w)
    y, content_h = spec["content"]
    tab_key = TABS[tab][1]
    if tab_key == "dashboard":
        draw_dashboard(win, st, density, y, content_h, w)
    elif tab_key == "logs":
        page = log_page_height(content_h, density)
        log_top = clamp_log_top(log_top, len(lines), page)
        draw_logs(
            win,
            lines,
            log_top,
            y,
            content_h,
            w,
            search=search,
            current=current_match,
            empty_message=empty_message,
            density=density,
        )
    elif tab_key == "system":
        draw_system(
            win,
            st,
            TAB_ACTIONS["system"],
            sels.get("system", 0),
            y,
            content_h,
            w,
            density=density,
        )
    else:
        draw_actions(
            win,
            TABS[tab][0],
            TAB_ACTIONS[tab_key],
            sels.get(tab_key, 0),
            y,
            content_h,
            w,
            density=density,
        )

    if toast:
        text = f" {toast} "
        attr = cp(3) | curses.A_REVERSE
    elif tab_key == "logs":
        compact = w < 45
        page = log_page_height(content_h, density)
        log_top = clamp_log_top(log_top, len(lines), page)
        start = min(log_top + 1, len(lines)) if lines else 0
        end = min(log_top + page, len(lines))
        flags = []
        if filter_level:
            flags.append(f"filter:{filter_level}")
        if follow:
            flags.append("follow")
        suffix = f" [{' '.join(flags)}]" if flags else ""
        if search:
            search_matches = find_matches(lines, search)
            total = len(search_matches)
            pos = 0
            if current_match is not None and total:
                try:
                    pos = search_matches.index(current_match) + 1
                except ValueError:
                    pos = 0
            if compact:
                text = f" /{search} ? help q "
            else:
                text = (
                    f" search: {search} ({pos}/{total}){suffix} {sep} n/N {sep} "
                    f"Esc clear {sep} d density {sep} ? help {sep} q quit "
                )
        else:
            if compact:
                text = f" {start}-{end}/{len(lines)}{suffix} ? help q "
            else:
                text = (
                    f" {start}-{end}/{len(lines)}{suffix} {sep} "
                    f"{GLYPHS['updown']} scroll {sep} g/G {sep} / search {sep} "
                    f"e/w filter {sep} f follow {sep} r {sep} d density {sep} "
                    "? help {sep} q quit "
                )
        attr = curses.A_REVERSE
    else:
        text = footer(tab_key, density)
        if w < 45:
            text = " ? help  q quit "
        attr = curses.A_REVERSE
    safe_addstr(win, h - 1, 0, text, attr)
    win.refresh()


def prompt_input(win, label):
    h, w = screen_size(win)
    if h < 3 or w < 8:
        return ""
    try:
        curses.echo()
        curses.curs_set(1)
        win.timeout(-1)
        width = max(1, w - 2)
        wrapped = []
        for raw_line in str(label).splitlines() or [""]:
            part = raw_line.rstrip()
            while len(part) > width:
                wrapped.append(part[:width])
                part = part[width:]
            wrapped.append(part)
        wrapped = wrapped[-max(1, h - 2) :]
        start_y = h - 1 - len(wrapped)
        for i, line in enumerate(wrapped):
            safe_addstr(win, start_y + i, 1, line + " ")
            try:
                win.clrtoeol()
            except curses.error:
                pass
        safe_addstr(win, h - 1, 1, "> ")
        try:
            win.clrtoeol()
        except curses.error:
            pass
        win.refresh()
        raw = win.getstr(h - 1, 3, max(1, min(40, w - 3)))
        return raw.decode("utf-8", "replace").strip()
    except Exception:
        return ""
    finally:
        try:
            curses.noecho()
            curses.curs_set(0)
            win.timeout(1000)
        except Exception:
            pass


def confirm(win, msg):
    return prompt_input(win, msg + " [y/N]").lower() in ("s", "sim", "y", "yes")


def choose(win, title, options, density="full"):
    sel = 0
    win.timeout(-1)
    try:
        while True:
            win.erase()
            screen_header(win, title)
            h, w = screen_size(win)
            top = 1 if is_essential(density) else 2
            visible = max(0, h - 1 - top)
            start, shown = action_window(sel, visible, len(options))
            for i in range(shown):
                idx = start + i
                label = options[idx][1]
                y = top + i
                text = f" {label} "[: max(0, w - 2)].ljust(max(0, w - 2))
                attr = curses.A_REVERSE if idx == sel else 0
                safe_addstr(win, y, 0, text, attr)
            safe_addstr(
                win,
                h - 1,
                0,
                f" {GLYPHS['updown']} Enter   q cancel ",
                curses.A_REVERSE,
            )
            win.refresh()
            ch = win.getch()
            if ch in (ord("q"), 27):
                return None
            if ch in (curses.KEY_UP, ord("k")):
                sel = (sel - 1) % len(options)
            elif ch in (curses.KEY_DOWN, ord("j")):
                sel = (sel + 1) % len(options)
            elif ch in (curses.KEY_ENTER, 10, 13):
                return options[sel][0]
    finally:
        win.timeout(1000)


def action_layout(h, density="full"):
    footer_y = max(0, h - 1)
    status_y = h - 2 if h >= 3 else None
    if is_essential(density):
        start = 1 if h >= 3 else 0
    else:
        start = 2 if h >= 4 else 1
    if status_y is None or status_y <= start:
        maxl = 0
    else:
        maxl = max(0, status_y - start)
    return start, maxl, status_y, footer_y


def run_action(win, title, argv, density="full"):
    was_paused = os.path.exists(paths.PAUSE) or os.path.exists(paths.PAUSED)
    win.timeout(200)
    try:
        proc = subprocess.Popen(
            ACTION + argv,
            cwd=REPO,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )
    except Exception as e:
        win.erase()
        screen_header(win, title)
        h, w = screen_size(win)
        start, maxl, status_y, footer_y = action_layout(h, density)
        error_text = f"error: failed to run: {e}"
        if maxl:
            safe_addstr(win, start, 1, error_text)
        elif status_y is not None:
            safe_addstr(win, status_y, 1, error_text)
        safe_addstr(win, footer_y, 0, " enter to return ", curses.A_REVERSE)
        win.timeout(-1)
        win.getch()
        win.timeout(1000)
        return 1

    q = queue.Queue()

    def reader():
        try:
            for line in proc.stdout:
                q.put(line.rstrip("\n"))
        finally:
            q.put(None)

    threading.Thread(target=reader, daemon=True).start()

    lines = deque(maxlen=500)
    started = time.time()
    canceled = False
    cancel_at = None
    finished = False
    while not finished:
        try:
            while True:
                item = q.get_nowait()
                if item is None:
                    finished = True
                    break
                lines.append(item)
        except queue.Empty:
            pass
        if proc.poll() is not None:
            finished = True
        if canceled and proc.poll() is None and time.time() - cancel_at > 5:
            proc.kill()

        win.erase()
        screen_header(win, title)
        h, w = screen_size(win)
        start, maxl, status_y, footer_y = action_layout(h, density)
        for i, line in enumerate(list(lines)[-maxl:] if maxl else []):
            safe_addstr(win, start + i, 1, line)
        if status_y is not None:
            safe_addstr(
                win,
                status_y,
                1,
                f"time: {int(time.time() - started)}s   (Ctrl+C cancels)",
            )
        safe_addstr(
            win,
            footer_y,
            0,
            " running... " if proc.poll() is None else " enter to return ",
            curses.A_REVERSE,
        )
        win.refresh()
        ch = win.getch()
        if ch == curses.KEY_RESIZE:
            continue
        if ch == 3 and proc.poll() is None and not canceled:
            canceled = True
            cancel_at = time.time()
            try:
                proc.send_signal(signal.SIGINT)
            except (AttributeError, OSError):
                proc.terminate()

    try:
        proc.wait(timeout=3)
    except Exception:
        proc.kill()
        try:
            proc.wait(timeout=3)
        except Exception:
            pass
    if canceled and argv and argv[0] in PAUSING_COMMANDS and not was_paused:
        service.resume()
    time.sleep(0.2)
    try:
        while True:
            item = q.get_nowait()
            if item is None:
                break
            lines.append(item)
    except queue.Empty:
        pass

    win.timeout(-1)
    win.erase()
    screen_header(win, title)
    h, w = screen_size(win)
    start, maxl, status_y, footer_y = action_layout(h, density)
    for i, line in enumerate(list(lines)[-maxl:] if maxl else []):
        safe_addstr(win, start + i, 1, line)
    exit_code = proc.returncode if proc.returncode is not None else "?"
    msg = "canceled" if canceled else f"done (exit {exit_code})"
    if status_y is not None:
        safe_addstr(win, status_y, 1, msg)
    safe_addstr(win, footer_y, 0, " enter to return ", curses.A_REVERSE)
    win.refresh()
    win.getch()
    win.timeout(1000)
    return proc.returncode if proc.returncode is not None else 1


def current_log():
    return logview.find_log(LOG, paths.LOG_DIR)


def run_deploy(win, density="full"):
    runtime = choose(win, "Runtime", deploy.RUNTIMES, density=density)
    if not runtime:
        return None
    modes = [
        (key, DEPLOY_MODE_LABELS_EN.get(key, label)) for key, label in deploy.MODES
    ]
    mode = choose(win, "Temp mode", modes, density=density)
    if not mode:
        return None
    if not confirm(
        win,
        f"Deploy {runtime} / {mode}? The host worker may be stopped.",
    ):
        return None
    rc = run_action(
        win,
        f"deploy {runtime}",
        ["deploy", "--runtime", runtime, "--tmp-mode", mode, "--yes"],
        density=density,
    )
    return f"deploy {runtime}: {'ok' if rc == 0 else f'failed ({rc})'}"


def run_maintenance(win, key, density="full"):
    sid = prompt_input(win, "topic sid:")
    if not (sid.isascii() and sid.isdigit()):
        return "error: sid must be numeric"
    if key == "verify":
        rc = run_action(win, f"verify {sid}", ["verify-topic", sid], density=density)
        return f"verify {sid}: {'ok' if rc == 0 else f'failed ({rc})'}"
    if key == "repair":
        if not confirm(win, f"resend missing messages for sid {sid}?"):
            return None
        force = confirm(
            win,
            "also delete extras? this may delete user messages",
        )
        argv = ["repair-topic", sid, "-y"]
        if force:
            argv.append("--force-extras")
        rc = run_action(win, f"repair {sid}", argv, density=density)
        return f"repair {sid}: {'ok' if rc == 0 else f'failed ({rc})'}"
    if key == "deep":
        if not confirm(win, f"deep-verify {sid} (5 files up to 200 MB)?"):
            return None
        rc = run_action(
            win, f"deep-verify {sid}", ["deep-verify", sid, "-y"], density=density
        )
        return f"deep-verify {sid}: {'ok' if rc == 0 else f'failed ({rc})'}"
    if key == "reset":
        if not confirm(win, f"DELETE and recreate topic {sid}?"):
            return None
        rc = run_action(
            win, f"reset {sid}", ["reset-topic", sid, "-y"], density=density
        )
        return f"reset {sid}: {'ok' if rc == 0 else f'failed ({rc})'}"
    return None


def dispatch_action(win, tab_key, key, density="full"):
    if tab_key == "worker":
        if key == "stop" and not confirm(win, "Stop the worker now?"):
            return None
        rc = run_action(win, key, [key], density=density)
        return f"{key}: {'ok' if rc == 0 else f'failed ({rc})'}"
    if tab_key == "settings":
        if key == "perf":
            perf_screen(win, density=density)
        elif key == "bootstrap":
            bootstrap_screen(win, density=density)
        elif key == "backup":
            backup_screen(win, density=density)
        return None
    if tab_key == "maintenance":
        return run_maintenance(win, key, density=density)
    if tab_key == "system" and key == "deploy":
        return run_deploy(win, density=density)
    return None


def perf_rows(values):
    rows = []
    for key in ("threads", "pool", "delay", "limit"):
        low, high = tuning.LIMITS.get(key, (0, 0))
        limits = f"{low}..{high}" if key in tuning.LIMITS else "0/200ms/1s"
        rows.append((key, str(values[key]), limits))
    return rows


def tuning_error_en(key, raw):
    env = tuning.ENV.get(key, key)
    if key == "delay":
        return f"error: {env} invalid: {raw!r} (use 0, 200ms, 1s, 2m)"
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        return f"error: {env} invalid: {raw!r}"
    low, high = tuning.LIMITS.get(key, (0, 0))
    if not low <= value <= high:
        return f"error: {env} out of {low}..{high}: {value}"
    return "error: invalid tuning value"


def perf_screen(win, density="full"):
    values, _ = tuning.effective({**tuning.file_values(), **os.environ})
    keys = [key for key, _, _ in perf_rows(values)]
    sel = 0
    message = ""
    essential = is_essential(density)
    win.timeout(-1)
    try:
        while True:
            rows = perf_rows(values)
            win.erase()
            h, w = screen_size(win)
            footer_y = h - 1
            screen_header(win, "Upload performance (tdl)")
            if essential:
                rows_start = 1
            else:
                config_y = 2 if h >= 6 else 1
                safe_addstr(win, config_y, 2, f"config: {tuning.label(values)}")
                rows_start = config_y + (2 if h >= 9 else 1)
            message_y = h - 2 if message and h >= 4 else None
            rows_limit = message_y if message_y is not None else footer_y
            visible = max(0, min(len(rows), rows_limit - rows_start))
            start = 0
            if visible and sel >= visible:
                start = min(sel - visible + 1, len(rows) - visible)
            for i in range(visible):
                idx = start + i
                key, value, limits = rows[idx]
                text = f" {key:<8} {value:<10} {limits:<12} "
                attr = curses.A_REVERSE if idx == sel else 0
                safe_addstr(win, rows_start + i, 2, text, attr)
            if message_y is not None:
                safe_addstr(win, message_y, 2, message, cp(3))
            safe_addstr(
                win,
                footer_y,
                0,
                f" {GLYPHS['updown']} choose   Enter edit   "
                "s save/restart   r defaults   q back ",
                curses.A_REVERSE,
            )
            win.refresh()
            win.timeout(-1)
            ch = win.getch()
            if ch in (ord("q"), 27):
                break
            if ch == curses.KEY_RESIZE:
                continue
            if ch in (curses.KEY_UP, ord("k")):
                sel = (sel - 1) % len(keys)
            elif ch in (curses.KEY_DOWN, ord("j")):
                sel = (sel + 1) % len(keys)
            elif ch in (curses.KEY_ENTER, 10, 13):
                key = keys[sel]
                raw = prompt_input(win, f"{key} [{values[key]}]:")
                if raw:
                    try:
                        values = tuning.validate({**values, key: raw})
                        message = "changed; press s to save"
                    except tuning.TuningError:
                        message = tuning_error_en(key, raw)
            elif ch == ord("s"):
                try:
                    values = tuning.validate(values)
                except tuning.TuningError:
                    message = "error: invalid tuning values"
                    continue
                try:
                    tuning.write_file(values)
                except OSError as exc:
                    message = f"error: could not save tuning: {exc}"
                    continue
                result = service.request_restart()
                if result is None:
                    message = "saved; restart the worker manually"
                elif result:
                    message = "saved; restart scheduled (applies after current block)"
                else:
                    message = "saved; failed to schedule restart"
            elif ch == ord("r"):
                values = dict(tuning.DEFAULTS)
                message = "defaults loaded; s to save"
    finally:
        win.timeout(1000)


def backup_rows(settings):
    return [
        ("Target", settings["dir"]),
        ("Automatic", "Yes" if settings["enabled"] else "No"),
        ("Retention", str(settings["keep"])),
        ("Full-raw", "Yes" if settings["include_raw"] else "No"),
    ]


def backup_screen(win, density="full"):
    settings = backup.load_settings()
    sel = 0
    message = ""
    timer = backup.timer_state()
    essential = is_essential(density)
    win.timeout(-1)
    try:
        while True:
            items = backup.list_backups(settings)
            last = items[0] if items else None
            win.erase()
            h, w = screen_size(win)
            footer_y = h - 1
            screen_header(win, "Backup")
            rows = backup_rows(settings)
            rows_y = 1 if essential else 2
            message_y = h - 2 if message and h >= 3 else None
            content_limit = message_y if message_y is not None else footer_y
            visible_rows = max(0, min(len(rows), content_limit - rows_y))
            for i in range(visible_rows):
                label, value = rows[i]
                attr = curses.A_REVERSE if i == sel else 0
                safe_addstr(win, rows_y + i, 2, f" {label:<10} {value:<50} ", attr)
            details_y = rows_y + len(rows)
            if details_y < content_limit:
                if last:
                    stamp = time.strftime(
                        "%Y-%m-%d %H:%M", time.localtime(last["mtime"])
                    )
                    text = (
                        f"last: {last['name']} "
                        f"({last['size'] / 1024**2:.1f} MiB, {stamp})"
                    )
                else:
                    text = "last: none"
                safe_addstr(win, details_y, 2, text, curses.A_DIM)
            if not essential and details_y + 1 < content_limit:
                safe_addstr(win, details_y + 1, 2, f"timer: {timer}", curses.A_DIM)
            if message_y is not None:
                safe_addstr(win, message_y, 2, message, cp(3))
            safe_addstr(
                win,
                footer_y,
                0,
                f" {GLYPHS['updown']} choose   Enter edit   s save   r run   q back ",
                curses.A_REVERSE,
            )
            win.refresh()
            win.timeout(-1)
            ch = win.getch()
            if ch in (ord("q"), 27):
                break
            if ch == curses.KEY_RESIZE:
                continue
            if ch in (curses.KEY_UP, ord("k")):
                sel = (sel - 1) % 4
            elif ch in (curses.KEY_DOWN, ord("j")):
                sel = (sel + 1) % 4
            elif ch in (curses.KEY_ENTER, 10, 13):
                if sel == 0:
                    raw = prompt_input(win, "Backup target:")
                    if raw:
                        settings["dir"] = os.path.expanduser(raw)
                elif sel == 1:
                    settings["enabled"] = not settings["enabled"]
                elif sel == 2:
                    raw = prompt_input(win, "How many backups to keep:")
                    if raw:
                        try:
                            value = int(raw)
                        except ValueError:
                            value = 0
                        if value >= 1:
                            settings["keep"] = value
                        else:
                            message = "error: retention must be >= 1"
                elif sel == 3:
                    settings["include_raw"] = not settings["include_raw"]
            elif ch == ord("s"):
                try:
                    settings, rc = backup.save_with_timer(settings, quiet=True)
                except OSError as exc:
                    message = f"error saving: {exc}"
                    continue
                if rc != 0:
                    message = f"timer failed ({rc}); previous settings restored"
                else:
                    message = "saved; timer applied"
                timer = backup.timer_state()
            elif ch == ord("r"):
                rc = run_action(win, "backup", ["backup", "run"], density=density)
                message = f"backup: {'ok' if rc == 0 else f'failed ({rc})'}"
    finally:
        win.timeout(1000)


def _bootstrap_preview(target, split, content_aware=True):
    if split:
        cmd = [
            sys.executable,
            "-m",
            "clonegram",
            "bootstrap",
            "--dry-run",
            "--json",
            "--size",
            target,
        ]
        if content_aware:
            cmd.append("--content-aware")
    else:
        cmd = [
            sys.executable,
            "-m",
            "clonegram",
            "bootstrap",
            "--dry-run",
            "--json",
            "--no-split",
        ]
    proc = subprocess.run(cmd, cwd=REPO, capture_output=True, text=True)
    if proc.returncode != 0:
        lines = (proc.stderr or proc.stdout).strip().splitlines()
        return {"error": lines[-1] if lines else f"exit {proc.returncode}"}
    try:
        return json.loads(proc.stdout)
    except ValueError as exc:
        return {"error": f"invalid json: {exc}"}


def bootstrap_rows(split, size_num, unit, content_aware=True):
    return [
        ("Split", "Yes" if split else "No"),
        ("Size", f"{size_num} {unit}" if split else "-"),
        ("Unit", unit if split else "-"),
        ("Preserve", "Yes" if (split and content_aware) else "No"),
    ]


def _bootstrap_apply(win, target, split, preview, content_aware=True, density="full"):
    if preview.get("error"):
        return
    if split:
        detail = f"Apply bootstrap {target}? This rewrites the manifest."
    else:
        detail = "Apply bootstrap WITHOUT splitting? This rewrites the manifest."
    if content_aware and split:
        detail += (
            f"\n{preview.get('done_preserved', 0)} done block(s) will be preserved."
        )
    if preview.get("done_affected"):
        detail += f"\n{preview['done_affected']} done block(s) will be redone."
    if preview.get("needs_yes"):
        detail += "\nThis requires -y."
    if not confirm(win, detail):
        return
    argv = ["bootstrap", "--split" if split else "--no-split"]
    if split:
        argv += ["--size", target]
        if content_aware:
            argv.append("--content-aware")
    if preview.get("needs_yes"):
        argv.append("-y")
    run_action(win, "bootstrap", argv, density=density)


def _preview_results(results, request_id):
    latest = None
    arrived = False
    while True:
        try:
            rid, result = results.get_nowait()
        except queue.Empty:
            break
        if rid == request_id:
            latest = result
            arrived = True
    return latest, arrived


def bootstrap_screen(win, density="full"):
    split = True
    size_num = "2"
    unit = "GiB"
    content_aware = True
    sel = 0
    preview = None
    computing = False
    request_id = 0
    results = queue.Queue()
    essential = is_essential(density)

    def start_preview():
        nonlocal computing, request_id
        request_id += 1
        current = request_id
        computing = True
        target = f"{size_num}{unit}"
        args = (target, split, content_aware)

        def run_preview():
            try:
                result = _bootstrap_preview(*args)
            except Exception as exc:
                result = {"error": str(exc)}
            results.put((current, result))

        threading.Thread(target=run_preview, daemon=True).start()

    start_preview()
    try:
        while True:
            result, arrived = _preview_results(results, request_id)
            if arrived:
                preview = result
                computing = False
            win.erase()
            h, w = screen_size(win)
            footer_y = h - 1
            screen_header(win, "Bootstrap / blocks")
            rows_y = 1 if essential else 2
            rows = bootstrap_rows(split, size_num, unit, content_aware)
            rows_visible = min(len(rows), max(0, h - rows_y - 2))
            start, shown = action_window(sel, rows_visible, len(rows))
            for i in range(shown):
                idx = start + i
                label, value = rows[idx]
                attr = curses.A_REVERSE if idx == sel else 0
                safe_addstr(win, rows_y + i, 2, f" {label:<9} {value:<12} ", attr)

            info_y = rows_y + rows_visible
            info = []
            if computing:
                info.append((f"calculating preview{GLYPHS['ellipsis']}", cp(3)))
            elif preview and preview.get("error"):
                detail = str(preview["error"]).strip()
                if detail.lower().startswith("erro:"):
                    detail = "error:" + detail[5:]
                elif not detail.lower().startswith("error:"):
                    detail = f"error: {detail}"
                info.append((detail, cp(2) | curses.A_BOLD))
            elif preview:
                info.append(
                    (
                        f"Preview: {preview.get('size_human', '?')} | "
                        f"{preview.get('blocks', 0)} blocks in "
                        f"{preview.get('topics', 0)} topics",
                        0,
                    )
                )
                if not essential:
                    info.append(
                        (
                            f"min {sizes.format_size(preview.get('min', 0))} | "
                            f"median {sizes.format_size(preview.get('median', 0))} | "
                            f"max {sizes.format_size(preview.get('max', 0))}",
                            0,
                        )
                    )
                if preview.get("over_4gib"):
                    info.append(
                        (
                            f"{preview['over_4gib']} block(s) >4GiB (album)",
                            cp(3),
                        )
                    )
                if preview.get("content_aware"):
                    info.append(
                        (
                            f"impact: {preview.get('done_preserved', 0)} done "
                            f"preserved; {preview.get('new_blocks', 0)} new",
                            cp(3),
                        )
                    )
                elif preview.get("done_affected"):
                    info.append(
                        (
                            f"impact: {preview['done_affected']} done in "
                            f"{preview.get('changed_sids', 0)} topic(s)",
                            cp(2),
                        )
                    )
                else:
                    info.append(("impact: no done blocks affected", curses.A_DIM))

            max_lines = max(0, footer_y - info_y)
            for i, (line, attr) in enumerate(info[:max_lines]):
                safe_addstr(win, info_y + i, 2, line, attr)

            safe_addstr(
                win,
                footer_y,
                0,
                f" {GLYPHS['updown']} choose   Enter edit   p preview   "
                "u unit   s apply   q back ",
                curses.A_REVERSE,
            )
            win.refresh()
            win.timeout(100 if computing else -1)
            ch = win.getch()
            if ch == -1:
                continue
            if ch in (ord("q"), 27):
                break
            if ch in (curses.KEY_UP, ord("k")):
                sel = (sel - 1) % 4
            elif ch in (curses.KEY_DOWN, ord("j")):
                sel = (sel + 1) % 4
            elif ch in (curses.KEY_ENTER, 10, 13):
                if sel == 0:
                    split = not split
                    start_preview()
                elif sel == 1 and split:
                    raw = prompt_input(win, f"Size ({unit}):")
                    if raw:
                        try:
                            sizes.parse_size(f"{raw}{unit}")
                        except ValueError:
                            continue
                        size_num = raw
                        start_preview()
                elif sel == 2 and split:
                    unit = "MiB" if unit == "GiB" else "GiB"
                    start_preview()
                elif sel == 3 and split:
                    content_aware = not content_aware
                    start_preview()
            elif ch == ord("u") and split:
                unit = "MiB" if unit == "GiB" else "GiB"
                start_preview()
            elif ch == ord("p"):
                start_preview()
            elif ch == ord("s") and preview and not computing:
                _bootstrap_apply(
                    win,
                    f"{size_num}{unit}",
                    split,
                    preview,
                    content_aware=content_aware,
                    density=density,
                )
    finally:
        win.timeout(1000)


def service_lines(state):
    if not state.get("installed"):
        return [
            ("Active", "?"),
            ("Boot", boot_label_en(state.get("enabled", "unknown")).upper()),
            ("Linger", "?"),
        ]
    active = "RUNNING" if state.get("active") else "STOPPED"
    boot = boot_label_en(state.get("enabled", "unknown")).upper()
    linger = state.get("linger")
    linger_text = "ON" if linger else "OFF" if linger is False else "?"
    return [("Active", active), ("Boot", boot), ("Linger", linger_text)]


def main(win):
    try:
        curses.curs_set(0)
    except curses.error:
        pass
    set_theme(tui_config.load_theme())

    load_totals()
    win.keypad(True)
    try:
        curses.mousemask(
            curses.ALL_MOUSE_EVENTS | getattr(curses, "REPORT_MOUSE_POSITION", 0)
        )
    except curses.error:
        pass
    win.timeout(1000)
    tab = 0
    sels = {key: 0 for key in TAB_ACTIONS}
    density = tui_config.load_density()
    log_top = 0
    all_lines = []
    lines = []
    log_empty = ""
    search = ""
    level_filter = ""
    follow = False
    matches = []
    match_idx = 0
    toast_text = ""
    toast_until = 0.0

    def show_toast(message, secs=3):
        nonlocal toast_text, toast_until
        toast_text = message
        toast_until = time.time() + secs

    def refresh_search():
        nonlocal matches, match_idx
        matches = find_matches(lines, search)
        match_idx = min(match_idx, max(0, len(matches) - 1))

    def reveal_match():
        nonlocal log_top
        if not matches:
            return
        h, _ = screen_size(win)
        page = log_page_height(tab_layout(h)["content"][1], density)
        index = matches[match_idx]
        if index < log_top:
            log_top = index
        elif index >= log_top + page:
            log_top = max(0, index - page + 1)

    def update_log_empty():
        nonlocal log_empty
        if lines:
            log_empty = ""
        elif all_lines:
            log_empty = "no matching lines"
        else:
            log_empty = log_empty_reason()

    def load_log_view():
        nonlocal all_lines, lines
        all_lines = log_lines()
        lines = filter_log_lines(all_lines, level_filter)
        refresh_search()
        update_log_empty()

    def select_tab(index):
        nonlocal tab, log_top
        tab = index % len(TABS)
        if TABS[tab][1] == "logs":
            load_log_view()
            h, _ = screen_size(win)
            page = log_page_height(tab_layout(h)["content"][1], density)
            if follow:
                log_top = max(0, len(lines) - page)
            elif matches:
                reveal_match()
            else:
                log_top = max(0, len(lines) - page)

    while True:
        if toast_text and time.time() > toast_until:
            toast_text = ""
        tab_key = TABS[tab][1]
        if tab_key == "logs":
            h, _ = screen_size(win)
            page = log_page_height(tab_layout(h)["content"][1], density)
            if follow:
                at_bottom = log_top >= max(0, len(lines) - page)
                load_log_view()
                if at_bottom:
                    log_top = max(0, len(lines) - page)
                else:
                    log_top = clamp_log_top(log_top, len(lines), page)
            else:
                log_top = clamp_log_top(log_top, len(lines), page)
        try:
            st = get_status()
        except (SystemExit, Exception) as exc:
            st = _error_status(str(exc) or exc.__class__.__name__)
        try:
            draw_ui(
                win,
                st,
                tab,
                sels,
                density,
                log_top,
                lines,
                toast_text,
                search,
                matches[match_idx] if matches else None,
                level_filter,
                follow,
                log_empty,
            )
        except curses.error:
            try:
                win.erase()
                win.refresh()
            except curses.error:
                pass
            continue
        ch = win.getch()
        if ch == -1:
            continue
        tab_key = TABS[tab][1]
        if ch == getattr(curses, "KEY_MOUSE", -1):
            try:
                _, mx, my, _, bstate = curses.getmouse()
            except curses.error:
                continue
            h, _ = screen_size(win)
            page = log_page_height(tab_layout(h)["content"][1], density)
            if bstate & getattr(curses, "BUTTON4_PRESSED", 0):
                if tab_key == "logs":
                    log_top = max(0, log_top - 3)
            elif bstate & getattr(curses, "BUTTON5_PRESSED", 0):
                if tab_key == "logs":
                    log_top = min(max(0, len(lines) - page), log_top + 3)
            elif bstate & (
                getattr(curses, "BUTTON1_CLICKED", 0)
                | getattr(curses, "BUTTON1_PRESSED", 0)
            ):
                target = mouse_target(tab, sels, win, my, mx, density=density)
                if target:
                    if target[0] == "tab":
                        select_tab(target[1])
                    else:
                        sels[tab_key] = target[1]
            continue
        if ch == 27 and tab_key == "logs" and search:
            search = ""
            matches = []
            match_idx = 0
            show_toast("search cleared")
            continue
        if ch in (ord("q"), 27):
            break
        if ch == 9:
            select_tab(tab + 1)
            continue
        if ch == getattr(curses, "KEY_BTAB", -1):
            select_tab(tab - 1)
            continue
        if ord("1") <= ch <= ord("6"):
            select_tab(ch - ord("1"))
            continue
        if ch == curses.KEY_RESIZE:
            try:
                if hasattr(curses, "update_lines_cols"):
                    curses.update_lines_cols()
            except curses.error:
                pass
            continue
        if ch == ord("?"):
            help_overlay(win, tab_key)
            continue
        if ch == ord("d"):
            old_density = density
            density = tui_config.toggle_density(density)
            if TABS[tab][1] == "logs" and follow:
                h, _ = screen_size(win)
                content_h = tab_layout(h)["content"][1]
                old_page = log_page_height(content_h, old_density)
                if log_top >= max(0, len(lines) - old_page):
                    log_top = max(0, len(lines) - log_page_height(content_h, density))
            try:
                tui_config.save_density(density)
            except OSError:
                show_toast("error: could not save preference")
            else:
                show_toast(f"density: {density}")
            continue

        if tab_key == "dashboard":
            if ch == ord("l"):
                select_tab(5)
            elif ch == ord("t"):
                theme = tui_config.toggle_theme(THEME)
                try:
                    tui_config.save_theme(theme)
                except OSError:
                    show_toast("error: could not save preference")
                else:
                    show_toast(f"theme: {theme}")
                set_theme(theme)
            elif ch == ord("r"):
                load_totals()
        elif tab_key == "logs":
            h, _ = screen_size(win)
            page = log_page_height(tab_layout(h)["content"][1], density)
            if ch == ord("/"):
                term = prompt_input(win, "Search:")
                if term.strip():
                    search = term.strip()
                    refresh_search()
                    match_idx = 0
                    if matches:
                        reveal_match()
                        show_toast(f"{len(matches)} match(es)")
                    else:
                        show_toast("no matches")
                continue
            if ch in (curses.KEY_UP, ord("k")):
                log_top = max(0, log_top - 1)
            elif ch in (curses.KEY_DOWN, ord("j")):
                log_top = min(max(0, len(lines) - page), log_top + 1)
            elif ch == curses.KEY_PPAGE:
                log_top = max(0, log_top - page)
            elif ch == curses.KEY_NPAGE:
                log_top = min(max(0, len(lines) - page), log_top + page)
            elif ch == ord("g"):
                log_top = 0
            elif ch == ord("G"):
                log_top = max(0, len(lines) - page)
            elif ch == ord("n") and matches:
                match_idx = (match_idx + 1) % len(matches)
                reveal_match()
            elif ch == ord("N") and matches:
                match_idx = (match_idx - 1) % len(matches)
                reveal_match()
            elif ch in (ord("e"), ord("w")):
                wanted = "error" if ch == ord("e") else "warn"
                level_filter = "" if level_filter == wanted else wanted
                lines = filter_log_lines(all_lines, level_filter)
                refresh_search()
                update_log_empty()
                if matches:
                    reveal_match()
                else:
                    log_top = max(0, len(lines) - page)
                show_toast(f"filter: {level_filter or 'off'}")
            elif ch == ord("f"):
                follow = not follow
                if follow:
                    log_top = max(0, len(lines) - page)
                show_toast(f"follow: {'on' if follow else 'off'}")
            elif ch == ord("r"):
                load_log_view()
                if matches:
                    reveal_match()
                else:
                    log_top = max(0, len(lines) - page)
                show_toast("log refreshed")
        elif tab_key == "system":
            if ch == ord("s"):
                if st["running"]:
                    if confirm(win, "Stop the worker now?"):
                        rc = run_action(win, "stop", ["stop"], density=density)
                        show_toast(f"stop: {'ok' if rc == 0 else f'failed ({rc})'}")
                else:
                    rc = run_action(win, "start", ["start"], density=density)
                    show_toast(f"start: {'ok' if rc == 0 else f'failed ({rc})'}")
            elif ch == ord("b"):
                action = (
                    "off" if str(st.get("boot", "")).startswith("enabled") else "on"
                )
                if confirm(win, f"Service at boot: {action}?"):
                    rc = run_action(
                        win,
                        f"service {action}",
                        ["service", action],
                        density=density,
                    )
                    show_toast(
                        f"service {action}: {'ok' if rc == 0 else f'failed ({rc})'}"
                    )
            else:
                actions = TAB_ACTIONS["system"]
                sel = sels.get("system", 0)
                if ch in (curses.KEY_UP, ord("k")):
                    sel = (sel - 1) % len(actions)
                elif ch in (curses.KEY_DOWN, ord("j")):
                    sel = (sel + 1) % len(actions)
                elif ch in (curses.KEY_ENTER, 10, 13):
                    message = dispatch_action(
                        win, "system", actions[sel][1], density=density
                    )
                    if message:
                        show_toast(message)
                sels["system"] = sel
        else:
            actions = TAB_ACTIONS[tab_key]
            sel = sels.get(tab_key, 0)
            if ch in (curses.KEY_UP, ord("k")):
                sel = (sel - 1) % len(actions)
            elif ch in (curses.KEY_DOWN, ord("j")):
                sel = (sel + 1) % len(actions)
            elif ch in (curses.KEY_ENTER, 10, 13):
                message = dispatch_action(
                    win, tab_key, actions[sel][1], density=density
                )
                if message:
                    show_toast(message)
            sels[tab_key] = sel


def run():
    os.environ.setdefault("ESCDELAY", "25")
    try:
        curses.wrapper(main)
    except KeyboardInterrupt:
        return 0
    except curses.error as e:
        print("error: terminal does not support curses:", e)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(run())
