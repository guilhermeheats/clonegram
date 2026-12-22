import os

HOME = os.path.expanduser("~")
BASE = os.environ.get("CLONEGRAM_DIR") or os.path.join(HOME, "Projects", "clonegram")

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
UNITS = os.path.join(BASE, "parts2-units.json")
ALERT_STATE = os.path.join(BASE, "alert-state.json")
WORKER_STATE = os.path.join(BASE, "worker-state.json")
BOT_TOKEN = os.environ.get("CLONEGRAM_BOT_TOKEN_FILE") or os.path.join(
    HOME, ".config/clonegram/bot.token"
)


def part_path(sid, name):
    return os.path.join(BASE, "parts2", str(sid), name)
