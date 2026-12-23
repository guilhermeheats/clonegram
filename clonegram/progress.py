import os
import re

ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
PERCENT_RE = re.compile(r"(\d+(?:\.\d+)?)%")
ETA_RE = re.compile(r"~ETA:\s*([0-9dhms.]+)")
SPEED_RE = re.compile(r"([0-9.]+\s*(?:[KMGTP]?B)?/s)")
SIZE_RE = re.compile(r"\[\s*([0-9.]+\s*(?:[KMGTP]?B)?)\s+in\s+([0-9dhms.]+)")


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


def read_block_progress(path, tail_bytes=32768):
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - tail_bytes))
            data = f.read()
    except OSError:
        return None
    return parse_tdl_progress(data.decode("utf-8", "replace"))


def bar(percent, width=20):
    width = max(1, int(width))
    try:
        value = float(percent)
    except (TypeError, ValueError):
        value = 0.0
    value = max(0.0, min(100.0, value))
    filled = int(round(value / 100 * width))
    return "[" + "#" * filled + "-" * (width - filled) + "]"
