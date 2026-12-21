import os

HOME = os.path.expanduser("~")


def env_file_path():
    return os.environ.get("CLONEGRAM_ENV_FILE") or os.path.join(
        HOME, ".config/clonegram/env"
    )


def load_env_file(path=None):
    path = path or env_file_path()
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            os.environ.setdefault(key.strip(), value.strip())


def _line_key(line):
    stripped = line.strip()
    if not stripped or stripped.startswith("#") or "=" not in stripped:
        return None
    return stripped.partition("=")[0].strip()


def update_env(updates, remove=(), path=None):
    """Grava chaves no env preservando comentários e chaves desconhecidas."""
    path = path or env_file_path()
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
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

    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(out) + "\n")
    os.chmod(path, 0o600)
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
        raise SystemExit(f"erro: defina {name} em ~/.config/clonegram/env")
    return value


DEFAULT_PART_TIMEOUT = 3 * 3600


def part_timeout():
    value = _int("CLONEGRAM_PART_TIMEOUT", DEFAULT_PART_TIMEOUT)
    return value if value > 0 else DEFAULT_PART_TIMEOUT
