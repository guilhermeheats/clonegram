import json
import os

HOME = os.path.expanduser("~")
VALID = ("full", "essential")
DEFAULT = "full"
THEMES = ("dark", "light", "mono")
DEFAULT_THEME = "dark"


def config_path():
    return os.environ.get("CLONEGRAM_TUI_FILE") or os.path.join(
        HOME, ".config/clonegram/tui.json"
    )


def _read(path=None):
    try:
        with open(path or config_path(), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def load_settings(path=None):
    data = _read(path)
    density = os.environ.get("CLONEGRAM_TUI_DENSITY") or data.get("density") or DEFAULT
    theme = os.environ.get("CLONEGRAM_TUI_THEME") or data.get("theme") or DEFAULT_THEME
    density = str(density).strip().lower()
    theme = str(theme).strip().lower()
    return {
        "density": density if density in VALID else DEFAULT,
        "theme": theme if theme in THEMES else DEFAULT_THEME,
    }


def save_settings(values, path=None):
    data = _read(path)
    if "density" in values:
        value = str(values["density"]).strip().lower()
        data["density"] = value if value in VALID else DEFAULT
    if "theme" in values:
        value = str(values["theme"]).strip().lower()
        data["theme"] = value if value in THEMES else DEFAULT_THEME
    data.setdefault("density", DEFAULT)
    data.setdefault("theme", DEFAULT_THEME)
    path = path or config_path()
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(tmp, path)
    return data


def load_density(path=None):
    return load_settings(path)["density"]


def save_density(value, path=None):
    value = value if value in VALID else DEFAULT
    save_settings({"density": value}, path)
    return value


def toggle_density(value):
    return "essential" if value == "full" else "full"


def load_theme(path=None):
    return load_settings(path)["theme"]


def save_theme(value, path=None):
    value = value if value in THEMES else DEFAULT_THEME
    save_settings({"theme": value}, path)
    return value


def toggle_theme(value):
    if value not in THEMES:
        return DEFAULT_THEME
    return THEMES[(THEMES.index(value) + 1) % len(THEMES)]
