import json
import os

HOME = os.path.expanduser("~")
VALID = ("full", "essential")
DEFAULT = "full"


def config_path():
    return os.environ.get("CLONEGRAM_TUI_FILE") or os.path.join(
        HOME, ".config/clonegram/tui.json"
    )


def load_density(path=None):
    env = (os.environ.get("CLONEGRAM_TUI_DENSITY") or "").strip().lower()
    if env in VALID:
        return env
    try:
        with open(path or config_path(), encoding="utf-8") as f:
            value = str(json.load(f).get("density", "")).lower()
    except (OSError, ValueError):
        return DEFAULT
    return value if value in VALID else DEFAULT


def save_density(value, path=None):
    value = value if value in VALID else DEFAULT
    path = path or config_path()
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"density": value}, f)
    os.replace(tmp, path)
    return value


def toggle_density(value):
    return "essential" if value == "full" else "full"
