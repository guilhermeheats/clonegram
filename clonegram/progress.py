import os
import re

ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
PERCENT_RE = re.compile(r"(\d+(?:\.\d+)?)%")
ETA_RE = re.compile(r"~ETA:\s*([0-9dhms.]+)")
SPEED_RE = re.compile(r"([0-9.]+\s*(?:[KMGTP]?B)?/s)")
SIZE_RE = re.compile(r"\[\s*([0-9.]+\s*(?:[KMGTP]?B)?)\s+in\s+([0-9dhms.]+)")
SCAN_CHUNK = 1 << 20

_STATE = {}


def clear_cache():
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


def _trailing_percent(segment):
    index = len(segment)
    while index > 0 and (48 <= segment[index - 1] <= 57 or segment[index - 1] == 46):
        index -= 1
    if index == len(segment):
        return None
    try:
        value = float(segment[index:])
    except ValueError:
        return None
    if value < 0 or value > 100:
        return None
    return value


def _scan_state(path):
    absolute = os.path.abspath(path)
    try:
        stat = os.stat(absolute)
    except OSError:
        _STATE.pop(absolute, None)
        return None
    state = _STATE.get(absolute)
    if state is None or state["inode"] != stat.st_ino or stat.st_size < state["offset"]:
        state = {
            "inode": stat.st_ino,
            "offset": 0,
            "carry": b"",
            "percent": None,
            "items_done": 0,
        }
        _STATE[absolute] = state
    if stat.st_size > state["offset"]:
        try:
            with open(absolute, "rb") as f:
                f.seek(state["offset"])
                while True:
                    chunk = f.read(SCAN_CHUNK)
                    if not chunk:
                        break
                    state["offset"] += len(chunk)
                    buffer = state["carry"] + chunk
                    parts = buffer.split(b"%")
                    state["carry"] = parts[-1][-4096:]
                    for segment in parts[:-1]:
                        value = _trailing_percent(segment)
                        if value is None:
                            continue
                        previous = state["percent"]
                        if previous is not None and previous >= 90 and value <= 5:
                            state["items_done"] += 1
                        state["percent"] = value
        except OSError:
            _STATE.pop(absolute, None)
            return None
    return state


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
    parsed = _parse_tail(path, tail_bytes)
    if parsed is None:
        return None
    state = _scan_state(path)
    items_done = state["items_done"] if state else 0
    total = None
    if isinstance(total_items, int) and not isinstance(total_items, bool):
        if total_items > 0:
            total = total_items
    overall = None
    current_item = None
    if total:
        done = min(items_done, total)
        current_item = min(done + 1, total)
        fraction = 0.0 if done >= total else parsed["percent"] / 100
        overall = round(min(100.0, (done + fraction) / total * 100), 1)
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
