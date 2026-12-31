import json
import os
import stat
import tempfile
import time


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


def prepare_temp(path, mode=None):
    parent = os.path.dirname(os.path.abspath(path)) or "."
    if not os.path.isdir(parent):
        os.makedirs(parent, mode=0o700, exist_ok=True)
        try:
            os.chmod(parent, 0o700)
        except OSError:
            pass
    target_mode = _target_mode(path, mode)
    fd, tmp = tempfile.mkstemp(
        prefix=f".{os.path.basename(path)}.",
        suffix=".tmp",
        dir=parent,
    )
    try:
        os.fchmod(fd, target_mode)
    finally:
        os.close(fd)
    return tmp


def commit_temp(tmp, path, mode=None):
    parent = os.path.dirname(os.path.abspath(path)) or "."
    os.chmod(tmp, _target_mode(path, mode))
    with open(tmp, "rb") as f:
        os.fsync(f.fileno())
    os.replace(tmp, path)
    _fsync_dir(parent)


def cleanup_stale_temps(path, max_age=4 * 3600):
    parent = os.path.dirname(os.path.abspath(path)) or "."
    prefix = f".{os.path.basename(path)}."
    try:
        entries = list(os.scandir(parent))
    except OSError:
        return
    cutoff = time.time() - max_age
    for entry in entries:
        if not (entry.name.startswith(prefix) and entry.name.endswith(".tmp")):
            continue
        try:
            if entry.is_file() and entry.stat().st_mtime < cutoff:
                os.remove(entry.path)
        except OSError:
            pass


def atomic_write_bytes(path, data, mode=None):
    target_mode = _target_mode(path, mode)
    tmp = prepare_temp(path, target_mode)
    try:
        with open(tmp, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        commit_temp(tmp, path, target_mode)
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
