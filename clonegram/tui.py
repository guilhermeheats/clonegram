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
    ("Sistema", "system"),
    ("Ajustes", "settings"),
    ("Manutenção", "maintenance"),
    ("Logs", "logs"),
]

TAB_ACTIONS = {
    "worker": [
        ("Iniciar worker", "start"),
        ("Parar worker", "stop"),
        ("Pausar worker", "pause"),
        ("Retomar worker", "resume"),
    ],
    "system": [
        ("Deploy (runtime/temp)", "deploy"),
    ],
    "settings": [
        ("Performance (upload)", "perf"),
        ("Bootstrap / blocos", "bootstrap"),
        ("Backup", "backup"),
    ],
    "maintenance": [
        ("Verificar tópico", "verify"),
        ("Reparar tópico", "repair"),
        ("Deep-verify (SHA-256)", "deep"),
        ("Resetar tópico", "reset"),
    ],
}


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
    part = f"sid {st['sid']} parte {st['part']}" if st["sid"] else ""
    return {
        "running": st["running"],
        "paused": st.get("paused", False),
        "pid": st["pid"],
        "uptime": st["uptime"],
        "part": part,
        "tmp": {"ram": "RAM", "disk": "disco"}.get(st["tmp"], st["tmp"]),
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
        return "CONCLUÍDO", cp(1) | curses.A_BOLD, GLYPHS["stop"]
    if not st["running"] and state == "failed_exhausted":
        return "BLOQUEADO", cp(2) | curses.A_BOLD, GLYPHS["pause"]
    if st["running"] and st.get("paused"):
        return "PAUSADO", cp(3) | curses.A_BOLD, GLYPHS["pause"]
    if st["running"]:
        return "RODANDO", cp(1) | curses.A_BOLD, GLYPHS["run"]
    return "PARADO", cp(2) | curses.A_BOLD, GLYPHS["stop"]


def format_eta(hours):
    if not hours:
        return GLYPHS["dash"]
    if hours >= 48:
        return f"~{hours / 24:.1f}d"
    return f"~{hours:.0f}h"


def draw_dashboard(win, st, density, y, h, w):
    status, attr, glyph = worker_state(st)
    uptime = f" há {st['uptime']}" if st.get("uptime") else ""
    error = st.get("error", "")
    limit = y + h - (1 if error else 0)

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
    tmp = f" {GLYPHS['sep']} {st['tmp']}" if st["tmp"] else ""
    if pct_on_part:
        part_line = f"Parte   {pct_text}  {part}{tmp}"
    else:
        part_line = f"Parte   {part}{tmp}"
    put(y + 1, part_line)

    row = y + 2
    block_pct = st.get("block_percent")
    min_height = 4 if density != "full" else 5 + (1 if w < 60 else 0)
    if block_pct is not None and h >= min_height:
        bar_width = max(8, min(20, w - 34))
        overall = st.get("block_overall_percent")
        shown_pct = overall if overall is not None else block_pct
        line = f"Bloco   {progress.bar(shown_pct, bar_width)} {shown_pct:5.1f}%"
        sep = GLYPHS["sep"]
        if st.get("block_current_item") and st.get("block_items_total"):
            line += f" {sep} item {st['block_current_item']}/{st['block_items_total']}"
        if st.get("block_eta"):
            line += f" {sep} ~{st['block_eta']}"
        if st.get("block_speed"):
            line += f" {sep} {st['block_speed']}"
        extra_block = [
            value for value in (st.get("block_bytes"), st.get("block_elapsed")) if value
        ]
        if extra_block:
            line += f" {sep} " + " / ".join(extra_block)
        put(row, line, cp(4))
        row += 1

    if density == "full":
        put(row, f"Taxa    {st['rate']:.2f} MB/s (últimos 10)")
        eta = f"ETA     {format_eta(st['eta'])}"
        offset = 0
        if w >= 60:
            if row < limit:
                safe_addstr(win, row, max(2, w - len(eta) - 3), eta)
        else:
            put(row + 1, eta)
            offset = 1
        boot = service.boot_label(st.get("boot", "unknown"))
        linger = (
            "ON" if st.get("linger") else "OFF" if st.get("linger") is False else "?"
        )
        sep = GLYPHS["sep"]
        line = (
            f"Falhas  {st['failed']} {sep} Upload {st['tune'] or '-'} {sep} "
            f"Boot {boot} {sep} Linger {linger}"
        )
        put(row + 1 + offset, line, cp(2) if st["failed"] else 0)
        tail_y = row + 3 + offset
    else:
        put(row, f"Falhas  {st['failed']}", cp(2) if st["failed"] else 0)
        tail_y = row + 2

    if h > tail_y - y + 1:
        if tail_y - 1 < limit:
            safe_hline(win, tail_y - 1, 1, curses.ACS_HLINE, w - 2)
        room = max(0, h - (tail_y - y) - 1 - (1 if error else 0))
        for i, line in enumerate(st["tail"][:room]):
            if tail_y + i < limit:
                safe_addstr(win, tail_y + i, 2, line, curses.A_DIM)
    if error and h > 0:
        safe_addstr(win, y + h - 1, 2, f"ERRO: {error}", cp(2) | curses.A_BOLD)


def draw_actions(win, title, actions, sel, y, h, w):
    if h < 3:
        return
    box(win, y, 1, h, w - 2, title)
    start, visible = action_window(sel, h - 2, len(actions))
    for i in range(visible):
        idx = start + i
        label = actions[idx][0]
        text = f" {GLYPHS['arrow']} {label} " if idx == sel else f"   {label} "
        attr = curses.A_REVERSE if idx == sel else 0
        safe_addstr(win, y + 1 + i, 3, text[: max(0, w - 5)], attr)


def system_state(st):
    boot = str(st.get("boot", "unknown"))
    return {
        "installed": boot not in ("unknown", "not-found"),
        "active": st["running"],
        "enabled": boot,
        "linger": st.get("linger"),
    }


def draw_system(win, st, actions, sel, y, h, w):
    if h < 4:
        return
    box_h = min(7, h)
    box(win, y, 1, box_h, w - 2, "Sistema")
    for i, (label, value) in enumerate(service_lines(system_state(st))):
        if y + 1 + i >= y + box_h - 1:
            break
        text = f"{label:<9} {value}"
        safe_addstr(win, y + 1 + i, 3, text[: max(0, w - 5)])
    hint_y = min(y + 5, y + box_h - 2)
    if hint_y > y + 3:
        hint = (
            f"s iniciar/parar {GLYPHS['sep']} b boot on/off "
            f"{GLYPHS['sep']} Enter deploy"
        )
        safe_addstr(win, hint_y, 3, hint[: max(0, w - 5)], curses.A_DIM)
    if h > 8:
        draw_actions(win, "Ações", actions, sel, y + 7, h - 7, w)


def mouse_target(tab, sels, win, my, mx):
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
        top = y + 8
        visible_h = content_h - 9
    else:
        top = y + 1
        visible_h = content_h - 2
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


def draw_logs(win, lines, top, y, h, w, search="", current=None, empty_message=""):
    if h < 3:
        return
    box(win, y, 1, h, w - 2, "Log")
    if not lines:
        safe_addstr(win, y + 1, 3, empty_message or "no log lines", cp(3))
        return
    visible = max(0, h - 2)
    top = clamp_log_top(top, len(lines), visible)
    needle = (search or "").casefold()
    for i, line in enumerate(lines[top : top + visible]):
        line_severity = logview.severity(line)
        attr = log_line_attr(line)
        if needle and needle in line.casefold():
            attr = curses.A_REVERSE if i + top == current else cp(3) | curses.A_BOLD
        marker = {"error": "!", "warn": "~"}.get(line_severity, " ")
        safe_addstr(win, y + 1 + i, 2, marker, attr)
        safe_addstr(win, y + 1 + i, 3, line[: max(0, w - 5)], attr)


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
            f" d densidade ({density})  t tema ({THEME})  l logs  r reload  "
            "? help  q sair "
        )
    if tab_key == "system":
        return (
            f" {GLYPHS['updown']} select  Enter deploy  s start/stop  "
            "b boot  ? help  q sair "
        )
    return f" {GLYPHS['updown']} navegar  Enter executar  Tab abas  ? help  q sair "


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
    header(
        win,
        f"CloneGram v{VERSION}  {GLYPHS['sep']}  {status.lower()}  {GLYPHS['sep']}  "
        f"boot {service.boot_label(st.get('boot', 'unknown'))}  "
        f"{GLYPHS['sep']}  linger {linger}",
    )
    if h < 3:
        safe_addstr(win, h - 1, 0, " q sair ", curses.A_REVERSE)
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
        page = max(1, content_h - 2)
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
        )
    elif tab_key == "system":
        draw_system(
            win, st, TAB_ACTIONS["system"], sels.get("system", 0), y, content_h, w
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
        )

    if toast:
        text = f" {toast} "
        attr = cp(3) | curses.A_REVERSE
    elif tab_key == "logs":
        compact = w < 45
        page = max(1, content_h - 2)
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
            sep = GLYPHS["sep"]
            if compact:
                text = f" /{search} ? help q "
            else:
                text = (
                    f" busca: {search} ({pos}/{total}){suffix} {sep} n/N {sep} "
                    f"Esc limpa {sep} ? help {sep} q sair "
                )
        else:
            sep = GLYPHS["sep"]
            if compact:
                text = f" {start}-{end}/{len(lines)}{suffix} ? help q "
            else:
                text = (
                    f" {start}-{end}/{len(lines)}{suffix} {sep} "
                    f"{GLYPHS['updown']} rolar {sep} g/G {sep} / busca {sep} "
                    f"e/w filtro {sep} f follow {sep} r {sep} ? help {sep} q sair "
                )
        attr = curses.A_REVERSE
    else:
        text = footer(tab_key, density)
        if w < 45:
            text = " ? help  q sair "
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
    return prompt_input(win, msg + " [s/N]").lower() in ("s", "sim", "y", "yes")


def choose(win, title, options):
    sel = 0
    win.timeout(-1)
    try:
        while True:
            win.erase()
            screen_header(win, title)
            h, w = screen_size(win)
            visible = max(0, h - 3)
            start, shown = action_window(sel, visible, len(options))
            for i in range(shown):
                idx = start + i
                label = options[idx][1]
                y = 2 + i
                text = f" {label} "[: max(0, w - 2)].ljust(max(0, w - 2))
                attr = curses.A_REVERSE if idx == sel else 0
                safe_addstr(win, y, 0, text, attr)
            safe_addstr(
                win,
                h - 1,
                0,
                f" {GLYPHS['updown']} Enter   q cancela ",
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


def action_layout(h):
    footer_y = max(0, h - 1)
    status_y = h - 2 if h >= 3 else None
    start = 2 if h >= 4 else 1
    if status_y is None or status_y <= start:
        maxl = 0
    else:
        maxl = max(0, status_y - start)
    return start, maxl, status_y, footer_y


def run_action(win, title, argv):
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
        start, maxl, status_y, footer_y = action_layout(h)
        error_text = f"erro ao executar: {e}"
        if maxl:
            safe_addstr(win, start, 1, error_text)
        elif status_y is not None:
            safe_addstr(win, status_y, 1, error_text)
        safe_addstr(win, footer_y, 0, " enter para voltar ", curses.A_REVERSE)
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
        start, maxl, status_y, footer_y = action_layout(h)
        for i, line in enumerate(list(lines)[-maxl:] if maxl else []):
            safe_addstr(win, start + i, 1, line)
        if status_y is not None:
            safe_addstr(
                win,
                status_y,
                1,
                f"tempo: {int(time.time() - started)}s   (Ctrl+C cancela)",
            )
        safe_addstr(
            win,
            footer_y,
            0,
            " executando... " if proc.poll() is None else " enter para voltar ",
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
    start, maxl, status_y, footer_y = action_layout(h)
    for i, line in enumerate(list(lines)[-maxl:] if maxl else []):
        safe_addstr(win, start + i, 1, line)
    exit_code = proc.returncode if proc.returncode is not None else "?"
    msg = "cancelado" if canceled else f"concluído (exit {exit_code})"
    if status_y is not None:
        safe_addstr(win, status_y, 1, msg)
    safe_addstr(win, footer_y, 0, " enter para voltar ", curses.A_REVERSE)
    win.refresh()
    win.getch()
    win.timeout(1000)
    return proc.returncode if proc.returncode is not None else 1


def current_log():
    return logview.find_log(LOG, paths.LOG_DIR)


def run_deploy(win):
    runtime = choose(win, "Runtime", deploy.RUNTIMES)
    if not runtime:
        return None
    mode = choose(win, "Modo de temp", deploy.MODES)
    if not mode:
        return None
    if not confirm(
        win,
        f"Deploy {runtime} / {mode}? O worker do host pode ser parado.",
    ):
        return None
    rc = run_action(
        win,
        f"deploy {runtime}",
        ["deploy", "--runtime", runtime, "--tmp-mode", mode, "--yes"],
    )
    return f"deploy {runtime}: {'ok' if rc == 0 else f'falhou ({rc})'}"


def run_maintenance(win, key):
    sid = prompt_input(win, "sid do tópico:")
    if not (sid.isascii() and sid.isdigit()):
        return "error: sid must be numeric"
    if key == "verify":
        rc = run_action(win, f"verificar {sid}", ["verify-topic", sid])
        return f"verificar {sid}: {'ok' if rc == 0 else f'falhou ({rc})'}"
    if key == "repair":
        if not confirm(win, f"reenviar faltantes do sid {sid}?"):
            return None
        force = confirm(
            win,
            "apagar também extras? isso pode apagar mensagens de usuários",
        )
        argv = ["repair-topic", sid, "-y"]
        if force:
            argv.append("--force-extras")
        rc = run_action(win, f"reparar {sid}", argv)
        return f"reparar {sid}: {'ok' if rc == 0 else f'falhou ({rc})'}"
    if key == "deep":
        if not confirm(win, f"deep-verify {sid} (5 arquivos até 200 MB)?"):
            return None
        rc = run_action(win, f"deep-verify {sid}", ["deep-verify", sid, "-y"])
        return f"deep-verify {sid}: {'ok' if rc == 0 else f'falhou ({rc})'}"
    if key == "reset":
        if not confirm(win, f"APAGAR e recriar o tópico {sid}?"):
            return None
        rc = run_action(win, f"reset {sid}", ["reset-topic", sid, "-y"])
        return f"reset {sid}: {'ok' if rc == 0 else f'falhou ({rc})'}"
    return None


def dispatch_action(win, tab_key, key):
    if tab_key == "worker":
        labels = {
            "start": "iniciar",
            "stop": "parar",
            "pause": "pausar",
            "resume": "retomar",
        }
        if key == "stop" and not confirm(win, "Parar o worker agora?"):
            return None
        rc = run_action(win, labels[key], [key])
        return f"{labels[key]}: {'ok' if rc == 0 else f'falhou ({rc})'}"
    if tab_key == "settings":
        if key == "perf":
            perf_screen(win)
        elif key == "bootstrap":
            bootstrap_screen(win)
        elif key == "backup":
            backup_screen(win)
        return None
    if tab_key == "maintenance":
        return run_maintenance(win, key)
    if tab_key == "system" and key == "deploy":
        return run_deploy(win)
    return None


def perf_rows(values):
    rows = []
    for key in ("threads", "pool", "delay", "limit"):
        low, high = tuning.LIMITS.get(key, (0, 0))
        limits = f"{low}..{high}" if key in tuning.LIMITS else "0/200ms/1s"
        rows.append((key, str(values[key]), limits))
    return rows


def perf_screen(win):
    values, _ = tuning.effective({**tuning.file_values(), **os.environ})
    keys = [key for key, _, _ in perf_rows(values)]
    sel = 0
    message = ""
    win.timeout(-1)
    try:
        while True:
            rows = perf_rows(values)
            win.erase()
            h, w = screen_size(win)
            footer_y = h - 1
            screen_header(win, "Performance do upload (tdl)")
            config_y = 2 if h >= 6 else 1
            safe_addstr(win, config_y, 2, f"config: {tuning.label(values)}")
            message_y = h - 2 if message and h >= 4 else None
            rows_start = config_y + (2 if h >= 9 else 1)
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
                f" {GLYPHS['updown']} escolhe   Enter edita   "
                "s salva/restart   r defaults   q volta ",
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
                        message = "alterado; pressione s para salvar"
                    except tuning.TuningError as exc:
                        message = f"erro: {exc}"
            elif ch == ord("s"):
                try:
                    values = tuning.validate(values)
                except tuning.TuningError as exc:
                    message = f"erro: {exc}"
                    continue
                try:
                    tuning.write_file(values)
                except OSError as exc:
                    message = f"error: could not save tuning: {exc}"
                    continue
                result = service.request_restart()
                if result is None:
                    message = "salvo; reinicie o worker manualmente"
                elif result:
                    message = "salvo; restart agendado (aplica após o bloco atual)"
                else:
                    message = "salvo; falha ao agendar o restart"
            elif ch == ord("r"):
                values = dict(tuning.DEFAULTS)
                message = "defaults carregados; s para salvar"
    finally:
        win.timeout(1000)


def backup_rows(settings):
    return [
        ("Destino", settings["dir"]),
        ("Automático", "Sim" if settings["enabled"] else "Não"),
        ("Retenção", str(settings["keep"])),
        ("Full-raw", "Sim" if settings["include_raw"] else "Não"),
    ]


def backup_screen(win):
    settings = backup.load_settings()
    sel = 0
    message = ""
    timer = backup.timer_state()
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
            rows_y = 2
            message_y = h - 2 if message and h >= 3 else None
            content_limit = message_y if message_y is not None else footer_y
            visible_rows = max(0, min(len(rows), content_limit - rows_y))
            for i in range(visible_rows):
                label, value = rows[i]
                attr = curses.A_REVERSE if i == sel else 0
                safe_addstr(win, rows_y + i, 2, f" {label:<9} {value:<50} ", attr)
            details_y = rows_y + len(rows)
            if details_y < content_limit:
                if last:
                    stamp = time.strftime(
                        "%Y-%m-%d %H:%M", time.localtime(last["mtime"])
                    )
                    text = (
                        f"último: {last['name']} "
                        f"({last['size'] / 1024**2:.1f} MiB, {stamp})"
                    )
                else:
                    text = "último: nenhum"
                safe_addstr(win, details_y, 2, text, curses.A_DIM)
            if details_y + 1 < content_limit:
                safe_addstr(win, details_y + 1, 2, f"timer: {timer}", curses.A_DIM)
            if message_y is not None:
                safe_addstr(win, message_y, 2, message, cp(3))
            safe_addstr(
                win,
                footer_y,
                0,
                f" {GLYPHS['updown']} escolhe   Enter edita   "
                "s salva   r executa   q volta ",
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
                    raw = prompt_input(win, "Destino do backup:")
                    if raw:
                        settings["dir"] = os.path.expanduser(raw)
                elif sel == 1:
                    settings["enabled"] = not settings["enabled"]
                elif sel == 2:
                    raw = prompt_input(win, "Manter quantos backups:")
                    if raw:
                        try:
                            value = int(raw)
                        except ValueError:
                            value = 0
                        if value >= 1:
                            settings["keep"] = value
                        else:
                            message = "erro: retenção deve ser >= 1"
                elif sel == 3:
                    settings["include_raw"] = not settings["include_raw"]
            elif ch == ord("s"):
                try:
                    settings, rc = backup.save_with_timer(settings, quiet=True)
                except OSError as exc:
                    message = f"erro ao salvar: {exc}"
                    continue
                if rc != 0:
                    message = (
                        f"timer falhou ({rc}); configurações anteriores restauradas"
                    )
                else:
                    message = "salvo; timer aplicado"
                timer = backup.timer_state()
            elif ch == ord("r"):
                rc = run_action(win, "backup", ["backup", "run"])
                message = f"backup: {'ok' if rc == 0 else f'falhou ({rc})'}"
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
        return {"error": f"json inválido: {exc}"}


def bootstrap_rows(split, size_num, unit, content_aware=True):
    return [
        ("Dividir", "Sim" if split else "Não"),
        ("Tamanho", f"{size_num} {unit}" if split else "-"),
        ("Unidade", unit if split else "-"),
        ("Preservar", "Sim" if (split and content_aware) else "Não"),
    ]


def _bootstrap_apply(win, target, split, preview, content_aware=True):
    if preview.get("error"):
        return
    if split:
        detail = f"Aplicar bootstrap {target}? Reescreve o manifesto."
    else:
        detail = "Aplicar bootstrap SEM dividir? Reescreve o manifesto."
    if content_aware and split:
        detail += (
            f"\n{preview.get('done_preserved', 0)} bloco(s) done serão preservados."
        )
    if preview.get("done_affected"):
        detail += f"\n{preview['done_affected']} bloco(s) done serão refeitos."
    if preview.get("needs_yes"):
        detail += "\nIsso exige -y."
    if not confirm(win, detail):
        return
    argv = ["bootstrap", "--split" if split else "--no-split"]
    if split:
        argv += ["--size", target]
        if content_aware:
            argv.append("--content-aware")
    if preview.get("needs_yes"):
        argv.append("-y")
    run_action(win, "bootstrap", argv)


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


def bootstrap_screen(win):
    split = True
    size_num = "2"
    unit = "GiB"
    content_aware = True
    sel = 0
    preview = None
    computing = False
    request_id = 0
    results = queue.Queue()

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
            screen_header(win, "Bootstrap / blocos")
            rows_y = 2
            rows = bootstrap_rows(split, size_num, unit, content_aware)
            rows_visible = min(len(rows), max(0, h - 4))
            start, shown = action_window(sel, rows_visible, len(rows))
            for i in range(shown):
                idx = start + i
                label, value = rows[idx]
                attr = curses.A_REVERSE if idx == sel else 0
                safe_addstr(win, rows_y + i, 2, f" {label:<9} {value:<12} ", attr)

            info_y = rows_y + rows_visible
            info = []
            if computing:
                info.append((f"calculando prévia{GLYPHS['ellipsis']}", cp(3)))
            elif preview and preview.get("error"):
                info.append((f"error: {preview['error']}", cp(2) | curses.A_BOLD))
            elif preview:
                info.append(
                    (
                        f"Prévia: {preview.get('size_human', '?')} | "
                        f"{preview.get('blocks', 0)} blocos em "
                        f"{preview.get('topics', 0)} tópicos",
                        0,
                    )
                )
                info.append(
                    (
                        f"min {sizes.format_size(preview.get('min', 0))} | "
                        f"mediana {sizes.format_size(preview.get('median', 0))} | "
                        f"max {sizes.format_size(preview.get('max', 0))}",
                        0,
                    )
                )
                if preview.get("over_4gib"):
                    info.append(
                        (
                            f"{preview['over_4gib']} bloco(s) >4GiB (álbum)",
                            cp(3),
                        )
                    )
                if preview.get("content_aware"):
                    info.append(
                        (
                            f"impacto: {preview.get('done_preserved', 0)} done "
                            f"preservados; {preview.get('new_blocks', 0)} novos",
                            cp(3),
                        )
                    )
                elif preview.get("done_affected"):
                    info.append(
                        (
                            f"impacto: {preview['done_affected']} done em "
                            f"{preview.get('changed_sids', 0)} tópico(s)",
                            cp(2),
                        )
                    )
                else:
                    info.append(("impacto: nenhum bloco done afetado", curses.A_DIM))

            max_lines = max(0, footer_y - info_y)
            for i, (line, attr) in enumerate(info[:max_lines]):
                safe_addstr(win, info_y + i, 2, line, attr)

            safe_addstr(
                win,
                footer_y,
                0,
                f" {GLYPHS['updown']} escolhe   Enter edita   p prévia   "
                "u unidade   s aplica   q volta ",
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
                    raw = prompt_input(win, f"Tamanho ({unit}):")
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
                )
    finally:
        win.timeout(1000)


def service_lines(state):
    if not state.get("installed"):
        return [
            ("Ativo", "?"),
            ("No boot", service.boot_label(state.get("enabled", "unknown")).upper()),
            ("Linger", "?"),
        ]
    active = "RODANDO" if state.get("active") else "PARADO"
    boot = service.boot_label(state.get("enabled", "unknown")).upper()
    linger = state.get("linger")
    linger_text = "ON" if linger else "OFF" if linger is False else "?"
    return [("Ativo", active), ("No boot", boot), ("Linger", linger_text)]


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
        page = max(1, tab_layout(h)["content"][1] - 2)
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
            page = max(1, tab_layout(h)["content"][1] - 2)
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
            page = max(1, tab_layout(h)["content"][1] - 2)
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
            page = max(1, tab_layout(h)["content"][1] - 2)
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
                target = mouse_target(tab, sels, win, my, mx)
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
            show_toast("busca limpa")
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

        if tab_key == "dashboard":
            if ch == ord("d"):
                density = tui_config.toggle_density(density)
                try:
                    tui_config.save_density(density)
                except OSError:
                    show_toast("error: could not save preference")
                else:
                    show_toast(f"densidade: {density}")
            elif ch == ord("l"):
                select_tab(5)
            elif ch == ord("t"):
                theme = tui_config.toggle_theme(THEME)
                try:
                    tui_config.save_theme(theme)
                except OSError:
                    show_toast("error: could not save preference")
                else:
                    show_toast(f"tema: {theme}")
                set_theme(theme)
            elif ch == ord("r"):
                load_totals()
        elif tab_key == "logs":
            h, _ = screen_size(win)
            page = max(1, tab_layout(h)["content"][1] - 2)
            if ch == ord("/"):
                term = prompt_input(win, "Buscar:")
                if term.strip():
                    search = term.strip()
                    refresh_search()
                    match_idx = 0
                    if matches:
                        reveal_match()
                        show_toast(f"{len(matches)} ocorrência(s)")
                    else:
                        show_toast("sem ocorrências")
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
                show_toast("log atualizado")
        elif tab_key == "system":
            if ch == ord("s"):
                if st["running"]:
                    if confirm(win, "Parar o worker agora?"):
                        rc = run_action(win, "parar", ["stop"])
                        show_toast(f"parar: {'ok' if rc == 0 else f'falhou ({rc})'}")
                else:
                    rc = run_action(win, "iniciar", ["start"])
                    show_toast(f"iniciar: {'ok' if rc == 0 else f'falhou ({rc})'}")
            elif ch == ord("b"):
                action = (
                    "off" if str(st.get("boot", "")).startswith("enabled") else "on"
                )
                if confirm(win, f"Serviço no boot: {action}?"):
                    rc = run_action(win, f"service {action}", ["service", action])
                    show_toast(
                        f"service {action}: {'ok' if rc == 0 else f'falhou ({rc})'}"
                    )
            else:
                actions = TAB_ACTIONS["system"]
                sel = sels.get("system", 0)
                if ch in (curses.KEY_UP, ord("k")):
                    sel = (sel - 1) % len(actions)
                elif ch in (curses.KEY_DOWN, ord("j")):
                    sel = (sel + 1) % len(actions)
                elif ch in (curses.KEY_ENTER, 10, 13):
                    message = dispatch_action(win, "system", actions[sel][1])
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
                message = dispatch_action(win, tab_key, actions[sel][1])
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
        print("erro: terminal incompatível com curses:", e)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(run())
