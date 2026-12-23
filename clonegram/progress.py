import os
import re
import threading

ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
ANSI_BYTES_RE = re.compile(rb"\x1b\[[0-9;?]*[ -/]*[@-~]")
LINE_SPLIT_RE = re.compile(rb"[\r\n]")
PERCENT_RE = re.compile(r"(\d+(?:\.\d+)?)%")
ETA_RE = re.compile(r"~ETA:\s*([0-9dhms.]+)")
SPEED_RE = re.compile(r"([0-9.]+\s*(?:[KMGTP]?B)?/s)")
SIZE_RE = re.compile(r"\[\s*([0-9.]+\s*(?:[KMGTP]?B)?)\s+in\s+([0-9dhms.]+)")
SCAN_CHUNK = 1 << 20
TAIL_FINGERPRINT = 64

_STATE = {}
_LOCK = threading.Lock()


def clear_cache():
    with _LOCK:
        _STATE.clear()


def parse_tdl_progress(text):
    if not text:
        return None
    clean = ANSI_RE.sub("", text).replace("\r", "\n")
    lines = [line.strip() for line in clean.splitlines() if "%" in line]
    for line in reversed(lines):
        matches = list(PERCENT_RE.finditer(line))
        if not matches:
            continue
        match = matches[-1]
        try:
            percent = float(match.group(1))
        except ValueError:
            continue
        percent = max(0.0, min(100.0, percent))
        tail = line[match.end() :]
        eta = ETA_RE.search(tail)
        speed = SPEED_RE.search(tail)
        size = SIZE_RE.search(tail)
        return {
            "percent": round(percent, 1),
            "eta": eta.group(1) if eta else "",
            "speed": " ".join(speed.group(1).split()) if speed else "",
            "bytes": " ".join(size.group(1).split()) if size else "",
            "elapsed": size.group(2) if size else "",
        }
    return None


def _done_line(line):
    clean = ANSI_BYTES_RE.sub(b"", line)
    return b"done!" in clean and b" in " in clean and b"/s]" in clean


def _scan_state(path):
    absolute = os.path.abspath(path)
    with _LOCK:
        try:
            handle = open(absolute, "rb")
        except OSError:
            _STATE.pop(absolute, None)
            return None
        with handle:
            try:
                stat = os.fstat(handle.fileno())
            except OSError:
                _STATE.pop(absolute, None)
                return None
            state = _STATE.get(absolute)
            reset = (
                state is None
                or state["inode"] != stat.st_ino
                or state["dev"] != stat.st_dev
                or stat.st_size < state["offset"]
            )
            if not reset and state["offset"] > 0:
                window = len(state["tail"])
                try:
                    handle.seek(state["offset"] - window)
                    fingerprint = handle.read(window)
                except OSError:
                    _STATE.pop(absolute, None)
                    return None
                if fingerprint != state["tail"]:
                    reset = True
            if reset:
                state = {
                    "inode": stat.st_ino,
                    "dev": stat.st_dev,
                    "offset": 0,
                    "carry": b"",
                    "carry_counted": False,
                    "tail": b"",
                    "items_done": 0,
                }
                _STATE[absolute] = state
            if stat.st_size > state["offset"]:
                try:
                    handle.seek(state["offset"])
                    while True:
                        chunk = handle.read(SCAN_CHUNK)
                        if not chunk:
                            break
                        state["offset"] += len(chunk)
                        state["tail"] = (state["tail"] + chunk)[-TAIL_FINGERPRINT:]
                        buffer = state["carry"] + chunk
                        parts = LINE_SPLIT_RE.split(buffer)
                        for segment in parts[:-1]:
                            if state["carry_counted"]:
                                state["carry_counted"] = False
                            elif _done_line(segment):
                                state["items_done"] += 1
                        last = parts[-1]
                        if _done_line(last):
                            if not state["carry_counted"]:
                                state["items_done"] += 1
                                state["carry_counted"] = True
                        elif len(last) > 8192:
                            state["carry_counted"] = False
                        state["carry"] = last[-8192:]
                except OSError:
                    _STATE.pop(absolute, None)
                    return None
            return state["items_done"]


def _parse_tail(path, tail_bytes):
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - tail_bytes))
            data = f.read()
    except OSError:
        return None
    return parse_tdl_progress(data.decode("utf-8", "replace"))


def read_block_progress(path, tail_bytes=32768, total_items=None):
    items_done_raw = _scan_state(path)
    if items_done_raw is None:
        return None
    parsed = _parse_tail(path, tail_bytes)
    if parsed is None:
        return None
    total = None
    if isinstance(total_items, int) and not isinstance(total_items, bool):
        if total_items > 0:
            total = total_items
    overall = None
    current_item = None
    if total:
        items_done = min(items_done_raw, total)
        current_item = min(items_done + 1, total)
        if items_done >= total:
            overall = 100.0
        else:
            fraction = parsed["percent"] / 100
            overall = round(
                min(100.0, (items_done + fraction) / total * 100),
                1,
            )
    else:
        items_done = items_done_raw
    parsed.update(
        {
            "items_done": items_done,
            "items_total": total,
            "current_item": current_item,
            "overall_percent": overall,
        }
    )
    return parsed


def bar(percent, width=20):
    width = max(1, int(width))
    try:
        value = float(percent)
    except (TypeError, ValueError):
        value = 0.0
    value = max(0.0, min(100.0, value))
    filled = int(round(value / 100 * width))
    return "[" + "#" * filled + "-" * (width - filled) + "]"
