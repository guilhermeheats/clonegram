import os

from .xdg_paths import (
    CONFIG_CORE_MARKERS,
    CONFIG_MARKERS,
    CORE_DATA_MARKERS,
    DATA_DIR_MARKERS,
    DATA_MARKERS,
    backup_dir,
    backup_file,
    bot_token,
    cache_home,
    config_conflict,
    config_dir,
    config_home,
    data_conflict,
    data_home,
    data_source,
    ensure_private_dir,
    env_file,
    has_legacy_data,
    has_xdg_data,
    home_dir,
    legacy_backup_dir,
    legacy_config_dir,
    legacy_data_dir,
    resolve_data_dir,
    runtime_dir,
    state_home,
    tui_file,
    user_unit_dir,
    xdg_cache_dir,
    xdg_config_dir,
    xdg_data_dir,
    xdg_state_dir,
)

HOME = home_dir()
CONFIG_DIR = config_dir()
BASE = resolve_data_dir()
CACHE_DIR = xdg_cache_dir()
BACKUP_DIR = backup_dir()

STATE = os.path.join(BASE, "forward-state.json")
PID = os.path.join(BASE, "worker.pid")
LOCK = os.path.join(BASE, "worker.lock")
MANIFEST = os.path.join(BASE, "parts2-manifest.json")
TOPICS = os.path.join(BASE, "dest-topics.json")
SIGS = os.path.join(BASE, "signatures.json")
RAW = os.path.join(BASE, "full-raw.json")
SOURCE_TOPICS = os.path.join(BASE, "source-topics.json")
TOPICS_MANIFEST = os.path.join(BASE, "topics-manifest.json")
CHATS = os.path.join(BASE, "chats.json")
LOG = os.path.join(BASE, "forward-run.log")
LOG_DIR = os.path.join(BASE, "forward-logs")
PAUSE = os.path.join(BASE, "pause")
PAUSED = os.path.join(BASE, "paused")
AUTH_PAUSED = os.path.join(BASE, "auth-paused")
TDL_AUTH_LOCK = os.path.join(BASE, "tdl-auth.lock")
TMP_DISK = os.environ.get("CLONEGRAM_TMP_DISK") or os.path.join(BASE, "tmp")
TMP_RAM = os.environ.get("CLONEGRAM_TMP_RAM") or "/dev/shm/clonegram"
UNITS = os.path.join(CACHE_DIR, "parts2-units.json")
ALERT_STATE = os.path.join(BASE, "alert-state.json")
WORKER_STATE = os.path.join(BASE, "worker-state.json")
BOT_TOKEN = bot_token()


def part_path(sid, name):
    return os.path.join(BASE, "parts2", str(sid), name)


__all__ = [
    "ALERT_STATE",
    "AUTH_PAUSED",
    "BACKUP_DIR",
    "BASE",
    "BOT_TOKEN",
    "CACHE_DIR",
    "CHATS",
    "CONFIG_CORE_MARKERS",
    "CONFIG_DIR",
    "CONFIG_MARKERS",
    "CORE_DATA_MARKERS",
    "DATA_DIR_MARKERS",
    "DATA_MARKERS",
    "HOME",
    "LOCK",
    "LOG",
    "LOG_DIR",
    "MANIFEST",
    "PAUSE",
    "PAUSED",
    "PID",
    "RAW",
    "SIGS",
    "SOURCE_TOPICS",
    "STATE",
    "TDL_AUTH_LOCK",
    "TMP_DISK",
    "TMP_RAM",
    "TOPICS",
    "TOPICS_MANIFEST",
    "UNITS",
    "WORKER_STATE",
    "backup_dir",
    "backup_file",
    "bot_token",
    "cache_home",
    "config_conflict",
    "config_dir",
    "config_home",
    "data_conflict",
    "data_home",
    "data_source",
    "ensure_private_dir",
    "env_file",
    "has_legacy_data",
    "has_xdg_data",
    "home_dir",
    "legacy_backup_dir",
    "legacy_config_dir",
    "legacy_data_dir",
    "part_path",
    "resolve_data_dir",
    "runtime_dir",
    "state_home",
    "tui_file",
    "user_unit_dir",
    "xdg_cache_dir",
    "xdg_config_dir",
    "xdg_data_dir",
    "xdg_state_dir",
]
