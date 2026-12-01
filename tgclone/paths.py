import os

HOME = os.path.expanduser("~")
BASE = os.environ.get("TGCLONE_DIR") or os.path.join(HOME, "Projects", "tg-clone")

STATE = os.path.join(BASE, "forward-state.json")
PID = os.path.join(BASE, "worker.pid")
LOCK = os.path.join(BASE, "worker.lock")
MANIFEST = os.path.join(BASE, "parts2-manifest.json")
TOPICS = os.path.join(BASE, "dest-topics.json")
SIGS = os.path.join(BASE, "signatures.json")
RAW = os.path.join(BASE, "full-raw.json")
LOG = os.path.join(BASE, "forward-run.log")
LOG_DIR = os.path.join(BASE, "forward-logs")
PAUSE = os.path.join(BASE, "pause")
PAUSED = os.path.join(BASE, "paused")
TMP_DISK = os.environ.get("TGCLONE_TMP_DISK") or os.path.join(BASE, "tmp")
TMP_RAM = os.environ.get("TGCLONE_TMP_RAM") or "/dev/shm/tgclone"
