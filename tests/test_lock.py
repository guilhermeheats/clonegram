import fcntl

from clonegram.lock import WorkerLock


def test_conflict(tmp_path):
    path = tmp_path / "worker.lock"
    with open(path, "w", encoding="utf-8") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            with WorkerLock(str(path)):
                pass
        except SystemExit as exc:
            assert exc.code == 75
        else:
            raise AssertionError("deveria sair com 75")


def test_acquire_and_release(tmp_path):
    path = tmp_path / "worker.lock"
    with WorkerLock(str(path)):
        pass
    with WorkerLock(str(path)):
        pass
