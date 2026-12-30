import os

from . import atomic, xdg_paths

UNIT_ENV_MARKER = "CLONEGRAM_UNIT_ENV"


def env_file_path():
    return xdg_paths.env_file()


def load_env_file(path=None):
    path = path or env_file_path()
    if not os.path.exists(path):
        return
    override = os.environ.get(UNIT_ENV_MARKER) == "1"
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            key = key.strip()
            if not key.startswith("CLONEGRAM_") or key == UNIT_ENV_MARKER:
                continue
            if override:
                os.environ[key] = value.strip()
            else:
                os.environ.setdefault(key, value.strip())


def _line_key(line):
    stripped = line.strip()
    if not stripped or stripped.startswith("#") or "=" not in stripped:
        return None
    return stripped.partition("=")[0].strip()


def update_env(updates, remove=(), path=None):
    """Write keys to the env file preserving comments and unknown keys."""
    path = path or env_file_path()
    parent = os.path.dirname(os.path.abspath(path))
    if os.path.abspath(parent) == os.path.abspath(xdg_paths.config_dir()):
        xdg_paths.ensure_private_dir(parent)
    else:
        os.makedirs(parent, mode=0o700, exist_ok=True)
    lines = []
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            lines = f.read().splitlines()

    pending = dict(updates)
    out = []
    for line in lines:
        key = _line_key(line)
        if key in pending:
            out.append(f"{key}={pending.pop(key)}")
        elif key in remove:
            continue
        else:
            out.append(line)
    out.extend(f"{key}={value}" for key, value in pending.items())

    atomic.atomic_write_text(path, "\n".join(out) + "\n", mode=0o600)
    return path


def _int(name, default=0):
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


def source_id():
    return _int("CLONEGRAM_SOURCE_ID")


def dest_id():
    return _int("CLONEGRAM_DEST_ID")


def chat_id():
    return _int("CLONEGRAM_CHAT_ID")


def raw_chat_id():
    return _int("CLONEGRAM_RAW_CHAT_ID")


def alert_chat_id():
    return _int("CLONEGRAM_ALERT_CHAT_ID")


def alert_thread_id():
    return _int("CLONEGRAM_ALERT_THREAD_ID")


def require(name, value):
    if not value:
        raise SystemExit(f"error: set {name} in the CloneGram env file")
    return value


DEFAULT_PART_TIMEOUT = 3 * 3600


def part_timeout():
    value = _int("CLONEGRAM_PART_TIMEOUT", DEFAULT_PART_TIMEOUT)
    return value if value > 0 else DEFAULT_PART_TIMEOUT
