import fcntl

from clonegram.lock import FileLock, WorkerLock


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


def test_file_lock_busy_and_release(tmp_path):
    path = tmp_path / "x.lock"
    with open(path, "w", encoding="utf-8") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        busy = FileLock(str(path))
        assert busy.acquire() is False
        assert busy.busy is True
        busy.release()
    lock = FileLock(str(path))
    assert lock.acquire() is True
    assert lock.busy is False
    lock.release()
    lock.release()


def test_file_lock_open_error(tmp_path):
    blocker = tmp_path / "blocker"
    blocker.write_text("x", encoding="utf-8")
    lock = FileLock(str(blocker / "x.lock"))
    assert lock.acquire() is False
    assert lock.busy is False
    assert lock.error
