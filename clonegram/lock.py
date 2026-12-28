import errno
import fcntl
import os

from . import paths


class FileLock:
    """Non-blocking lock on an arbitrary file (False if busy/error)."""

    def __init__(self, path):
        self.path = path
        self.busy = False
        self.error = ""
        self._fp = None

    def acquire(self):
        try:
            directory = os.path.dirname(self.path)
            if directory:
                os.makedirs(directory, exist_ok=True)
            fp = open(self.path, "a+", encoding="utf-8")
        except OSError as exc:
            self.error = str(exc)
            return False
        try:
            fcntl.flock(fp, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            fp.close()
            self.busy = isinstance(exc, BlockingIOError) or exc.errno in (
                errno.EAGAIN,
                errno.EWOULDBLOCK,
            )
            self.error = str(exc)
            return False
        self._fp = fp
        return True

    def release(self):
        if self._fp is not None:
            try:
                fcntl.flock(self._fp, fcntl.LOCK_UN)
            finally:
                self._fp.close()
                self._fp = None


class WorkerLock:
    def __init__(self, path=None, exit_code=75):
        self.path = path or paths.LOCK
        self.exit_code = exit_code
        self._fp = None

    def __enter__(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        self._fp = open(self.path, "w", encoding="utf-8")
        try:
            fcntl.flock(self._fp, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            print("error: another worker is already running (worker.lock)", flush=True)
            raise SystemExit(self.exit_code)
        return self

    def __exit__(self, *exc):
        if self._fp:
            fcntl.flock(self._fp, fcntl.LOCK_UN)
            self._fp.close()
            self._fp = None
