#!/usr/bin/env python3
import os


def _int(name, default=0):
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


SOURCE_ID = _int("TGCLONE_SOURCE_ID")
DEST_ID = _int("TGCLONE_DEST_ID")
CHAT_ID = _int("TGCLONE_CHAT_ID")
RAW_CHAT_ID = _int("TGCLONE_RAW_CHAT_ID")


def require(name, value):
    if not value:
        raise SystemExit(f"erro: defina {name} em ~/.config/tgclone/env")
    return value
