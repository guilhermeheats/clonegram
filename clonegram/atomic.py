import json
import os
import stat
import tempfile


def _fsync_dir(directory):
    try:
        fd = os.open(directory, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def _target_mode(path, mode):
    if mode is not None:
        return mode
    try:
        return stat.S_IMODE(os.stat(path).st_mode)
    except OSError:
        return 0o600


def atomic_write_bytes(path, data, mode=None):
    parent = os.path.dirname(os.path.abspath(path)) or "."
    os.makedirs(parent, exist_ok=True)
    target_mode = _target_mode(path, mode)
    fd, tmp = tempfile.mkstemp(
        prefix=f".{os.path.basename(path)}.",
        suffix=".tmp",
        dir=parent,
    )
    try:
        with os.fdopen(fd, "wb") as f:
            os.fchmod(f.fileno(), target_mode)
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        _fsync_dir(parent)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def atomic_write_text(path, text, mode=None, encoding="utf-8"):
    atomic_write_bytes(path, text.encode(encoding), mode=mode)


def atomic_write_json(path, data, mode=None, **dump_kwargs):
    text = json.dumps(data, **dump_kwargs)
    atomic_write_text(path, text + "\n", mode=mode)
