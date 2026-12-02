import fcntl
import os

from . import paths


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
            print("erro: outro worker já está rodando (worker.lock)", flush=True)
            raise SystemExit(self.exit_code)
        return self

    def __exit__(self, *exc):
        if self._fp:
            fcntl.flock(self._fp, fcntl.LOCK_UN)
            self._fp.close()
            self._fp = None
