import os

HOME = os.path.expanduser("~")


def env_file_path():
    return os.environ.get("TGCLONE_ENV_FILE") or os.path.join(
        HOME, ".config/tgclone/env"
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


def _int(name, default=0):
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


def source_id():
    return _int("TGCLONE_SOURCE_ID")


def dest_id():
    return _int("TGCLONE_DEST_ID")


def chat_id():
    return _int("TGCLONE_CHAT_ID")


def raw_chat_id():
    return _int("TGCLONE_RAW_CHAT_ID")


def require(name, value):
    if not value:
        raise SystemExit(f"erro: defina {name} em ~/.config/tgclone/env")
    return value
