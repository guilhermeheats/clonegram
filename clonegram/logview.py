import gzip
import os
import re
import stat
import struct
import zlib
from collections import deque

ANSI_RE = re.compile(
    r"\x1b\[[0-9;?]*[ -/]*[@-~]"
    r"|\x9b[0-9;?]*[ -/]*[@-~]"
    r"|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\|$)"
    r"|\x9d[^\x07\x9c]*(?:\x07|\x9c|$)"
    r"|\x1b[P_^][^\x1b]*(?:\x1b\\|$)"
    r"|\x1b[()][A-Za-z0-9]"
)
CONTROL_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")
ERROR_RE = re.compile(
    r"\b(?:error|failed|failure|timeout|unauthorized|traceback|exception)\b"
    r"|\bauth(?:\b|_)",
    re.IGNORECASE,
)
WARN_RE = re.compile(r"\b(?:warn|warning|skip|retry|retrying)\b", re.IGNORECASE)
LINE_BREAK_RE = re.compile(rb"\r\n|\r|\n")
FOLLOW_INTERVAL = 0.25
TAIL_FINGERPRINT = 64
MAX_LINE_BYTES = 1 << 20
MAX_GZIP_BYTES = 64 << 20
READ_ERRORS = (OSError, EOFError, zlib.error, struct.error)


def is_compressed(path):
    return str(path).endswith(".gz")


def is_regular(path):
    try:
        return stat.S_ISREG(os.lstat(path).st_mode)
    except OSError:
        return False


def open_binary(path):
    if is_compressed(path):
        return gzip.open(path, "rb")
    return open(path, "rb")


def log_files(log_dir):
    try:
        entries = list(os.scandir(log_dir))
    except OSError:
        return []
    found = []
    for entry in entries:
        name = entry.name
        if not (name.endswith(".log") or name.endswith(".log.gz")):
            continue
        try:
            if not entry.is_file(follow_symlinks=False):
                continue
            info = entry.stat(follow_symlinks=False)
            if not stat.S_ISREG(info.st_mode):
                continue
        except OSError:
            continue
        found.append((entry.path, info.st_mtime))
    return found


def tail_text(path, max_bytes):
    if max_bytes is None or max_bytes <= 0 or not is_regular(path):
        return ""
    try:
        if not is_compressed(path):
            with open(path, "rb") as handle:
                handle.seek(0, os.SEEK_END)
                size = handle.tell()
                handle.seek(max(0, size - max_bytes))
                return handle.read().decode("utf-8", "replace")
        buffer = bytearray()
        read_total = 0
        with gzip.open(path, "rb") as handle:
            while read_total < MAX_GZIP_BYTES:
                chunk = handle.read(min(65536, MAX_GZIP_BYTES - read_total))
                if not chunk:
                    break
                read_total += len(chunk)
                buffer.extend(chunk)
                if len(buffer) > max_bytes:
                    del buffer[: len(buffer) - max_bytes]
        return bytes(buffer).decode("utf-8", "replace")
    except READ_ERRORS:
        return ""


def tail_lines(path, limit):
    if limit is None or limit <= 0 or not is_regular(path):
        return []
    try:
        return read_lines(path, limit=limit)
    except READ_ERRORS:
        return []


def clean_line(line):
    text = ANSI_RE.sub("", line).replace("\r", "")
    return CONTROL_RE.sub("", text).rstrip("\n")


def severity(line):
    if ERROR_RE.search(line):
        return "error"
    if WARN_RE.search(line):
        return "warn"
    return "info"


def matches_grep(line, pattern):
    if not pattern:
        return True
    return pattern.casefold() in line.casefold()


def matches_level(line, level):
    if not level or level == "info":
        return True
    level_severity = severity(line)
    if level == "error":
        return level_severity == "error"
    if level == "warn":
        return level_severity in ("error", "warn")
    return True


def matches(line, grep=None, level=None):
    return matches_grep(line, grep) and matches_level(line, level)


def read_lines(path, limit=None, grep=None, level=None, max_bytes=None):
    if limit is not None and limit <= 0:
        return []
    selected = deque(maxlen=limit) if limit is not None else []
    pending = b""
    remaining = (
        MAX_GZIP_BYTES if max_bytes is None and is_compressed(path) else max_bytes
    )

    def consume(chunk):
        nonlocal pending
        data = pending + chunk
        pending = b""
        pos = 0
        for match in LINE_BREAK_RE.finditer(data):
            if match.group() == b"\r" and match.end() == len(data):
                break
            line = clean_line(data[pos : match.start()].decode("utf-8", "replace"))
            if matches(line, grep=grep, level=level):
                selected.append(line)
            pos = match.end()
        pending = data[pos:]
        if len(pending) > MAX_LINE_BYTES:
            pending = pending[-MAX_LINE_BYTES:]

    try:
        with open_binary(path) as handle:
            while True:
                if remaining is not None:
                    if remaining <= 0:
                        break
                    size = min(65536, remaining)
                else:
                    size = 65536
                chunk = handle.read(size)
                if not chunk:
                    break
                if remaining is not None:
                    remaining -= len(chunk)
                consume(chunk)
    except (gzip.BadGzipFile, EOFError, zlib.error, struct.error):
        return list(selected)
    if pending:
        line = clean_line(pending.decode("utf-8", "replace"))
        if matches(line, grep=grep, level=level):
            selected.append(line)
    return list(selected)


def find_log(primary, log_dir):
    if is_regular(primary):
        return primary
    candidates = log_files(log_dir)
    if not candidates:
        return None
    return max(
        candidates,
        key=lambda item: (item[1], not item[0].endswith(".gz")),
    )[0]


class LogFollower:
    def __init__(self, path):
        self.path = path
        self._handle = None
        self._pending = b""
        self._offset = 0
        self._ident = None
        self._fingerprint = b""
        self._open(at_end=True)

    @property
    def offset(self):
        return self._offset

    def _close_handle(self):
        if self._handle is not None:
            try:
                self._handle.close()
            except OSError:
                pass
            self._handle = None

    def _capture_fingerprint(self):
        self._fingerprint = b""
        if self._handle is None or self._offset <= 0:
            return
        try:
            current = self._handle.tell()
            start = max(0, self._offset - TAIL_FINGERPRINT)
            self._handle.seek(start)
            self._fingerprint = self._handle.read(self._offset - start)
            self._handle.seek(current)
        except OSError:
            self._fingerprint = b""

    def _open(self, at_end):
        self._close_handle()
        self._pending = b""
        self._fingerprint = b""
        try:
            handle = open(self.path, "rb")
        except OSError:
            self._offset = 0
            self._ident = None
            return
        self._handle = handle
        try:
            stat = os.fstat(handle.fileno())
            self._ident = (stat.st_dev, stat.st_ino)
        except OSError:
            self._ident = None
        if at_end:
            handle.seek(0, os.SEEK_END)
        else:
            handle.seek(0)
        self._offset = handle.tell()
        self._capture_fingerprint()

    def _reset_to_start(self):
        self._handle.seek(0)
        self._offset = 0
        self._pending = b""
        self._fingerprint = b""

    def _fingerprint_matches(self):
        if not self._fingerprint:
            return True
        try:
            current = self._handle.tell()
            start = max(0, self._offset - len(self._fingerprint))
            self._handle.seek(start)
            actual = self._handle.read(len(self._fingerprint))
            self._handle.seek(current)
        except OSError:
            return False
        return actual == self._fingerprint

    def close(self):
        self._close_handle()

    def poll(self):
        try:
            path_stat = os.stat(self.path)
        except OSError:
            return []
        if self._handle is None:
            self._open(at_end=False)
            if self._handle is None:
                return []
        else:
            try:
                handle_stat = os.fstat(self._handle.fileno())
            except OSError:
                self._open(at_end=False)
                if self._handle is None:
                    return []
            else:
                path_ident = (path_stat.st_dev, path_stat.st_ino)
                handle_ident = (handle_stat.st_dev, handle_stat.st_ino)
                if path_ident != handle_ident or self._ident != handle_ident:
                    self._open(at_end=False)
                    if self._handle is None:
                        return []
                elif (
                    path_stat.st_size < self._offset or not self._fingerprint_matches()
                ):
                    self._reset_to_start()
        try:
            chunks = []
            while True:
                data = self._handle.read(65536)
                if not data:
                    break
                chunks.append(data)
            new_data = b"".join(chunks)
            self._offset = self._handle.tell()
        except OSError:
            return []
        if not chunks:
            return []
        self._fingerprint = (self._fingerprint + new_data)[-TAIL_FINGERPRINT:]
        raw = self._pending + new_data
        self._pending = b""
        lines = []
        pos = 0
        for match in LINE_BREAK_RE.finditer(raw):
            if match.group() == b"\r" and match.end() == len(raw):
                break
            lines.append(raw[pos : match.start()].decode("utf-8", "replace"))
            pos = match.end()
        self._pending = raw[pos:]
        if len(self._pending) > MAX_LINE_BYTES:
            self._pending = self._pending[-MAX_LINE_BYTES:]
        return [clean_line(line) for line in lines]
