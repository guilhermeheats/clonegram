import os
import pwd
import stat

CONFIG_MARKERS = ("env", "bot.token", "tui.json", "backup.json")
CONFIG_CORE_MARKERS = ("env", "bot.token")
CORE_DATA_MARKERS = ("forward-state.json", "parts2-manifest.json")
DATA_MARKERS = (
    "forward-state.json",
    "parts2-manifest.json",
    "full-raw.json",
    "chats.json",
    "source-topics.json",
    "dest-topics.json",
    "signatures.json",
    "worker-state.json",
)
DATA_DIR_MARKERS = ("parts2",)


def home_dir():
    home = os.path.expanduser("~")
    if home and os.path.isabs(home):
        return os.path.normpath(home)
    try:
        home = pwd.getpwuid(os.getuid()).pw_dir
    except (KeyError, OSError):
        home = ""
    if not home or not os.path.isabs(home):
        raise OSError("cannot resolve an absolute home directory")
    return os.path.normpath(home)


def _xdg_dir(name, *default_parts):
    value = os.environ.get(name, "")
    if value and os.path.isabs(value):
        return os.path.normpath(value)
    return os.path.join(home_dir(), *default_parts)


def config_home():
    return _xdg_dir("XDG_CONFIG_HOME", ".config")


def data_home():
    return _xdg_dir("XDG_DATA_HOME", ".local", "share")


def state_home():
    return _xdg_dir("XDG_STATE_HOME", ".local", "state")


def cache_home():
    return _xdg_dir("XDG_CACHE_HOME", ".cache")


def runtime_dir():
    value = os.environ.get("XDG_RUNTIME_DIR", "")
    if value and os.path.isabs(value):
        return os.path.normpath(value)
    return ""


def legacy_config_dir():
    return os.path.join(home_dir(), ".config", "clonegram")


def xdg_config_dir():
    return os.path.join(config_home(), "clonegram")


def legacy_data_dir():
    return os.path.join(home_dir(), "Projects", "clonegram")


def xdg_data_dir():
    return os.path.join(data_home(), "clonegram")


def xdg_state_dir():
    return os.path.join(state_home(), "clonegram")


def xdg_cache_dir():
    return os.path.join(cache_home(), "clonegram")


def backup_dir():
    return os.path.join(data_home(), "clonegram-backups")


def legacy_backup_dir():
    return os.path.join(home_dir(), "Projects", "Backups", "clonegram-backup")


def ensure_private_dir(path):
    path = os.path.abspath(path)
    if os.path.islink(path):
        raise OSError(f"refusing symlink directory: {path}")
    os.makedirs(path, mode=0o700, exist_ok=True)
    if not os.path.isdir(path):
        raise OSError(f"not a directory: {path}")
    os.chmod(path, 0o700)
    return path


def _dir_has_file(directory):
    stack = [directory]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    try:
                        if entry.is_symlink():
                            continue
                        if entry.is_file(follow_symlinks=False):
                            return True
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(entry.path)
                    except OSError:
                        continue
        except OSError:
            continue
    return False


def _regular_marker(path):
    try:
        return stat.S_ISREG(os.lstat(path).st_mode)
    except OSError:
        return False


def _has_markers(directory, names, dirs=()):
    try:
        for name in names:
            if _regular_marker(os.path.join(directory, name)):
                return True
        for name in dirs:
            path = os.path.join(directory, name)
            if os.path.isdir(path) and not os.path.islink(path):
                if _dir_has_file(path):
                    return True
    except OSError:
        return False
    return False


def _has_all_markers(directory, names):
    return all(_regular_marker(os.path.join(directory, name)) for name in names)


def has_legacy_data(path=None):
    return _has_markers(
        path or legacy_data_dir(),
        DATA_MARKERS,
        DATA_DIR_MARKERS,
    )


def has_xdg_data(path=None):
    return _has_markers(
        path or xdg_data_dir(),
        DATA_MARKERS,
        DATA_DIR_MARKERS,
    )


def config_dir():
    legacy = legacy_config_dir()
    xdg = xdg_config_dir()
    if xdg == legacy:
        return xdg
    xdg_any = _has_markers(xdg, CONFIG_MARKERS)
    legacy_any = _has_markers(legacy, CONFIG_MARKERS)
    if not xdg_any:
        return legacy if legacy_any else xdg
    if not legacy_any:
        return xdg
    xdg_core = _has_markers(xdg, CONFIG_CORE_MARKERS)
    legacy_core = _has_markers(legacy, CONFIG_CORE_MARKERS)
    if legacy_core and not xdg_core:
        return legacy
    return xdg


def _config_file(name, env_name):
    override = os.environ.get(env_name)
    if override:
        return override
    xdg = os.path.join(xdg_config_dir(), name)
    legacy = os.path.join(legacy_config_dir(), name)
    if xdg != legacy and not _regular_marker(xdg) and _regular_marker(legacy):
        return legacy
    return xdg


def _xdg_data_selected():
    xdg_any = has_xdg_data()
    legacy_any = has_legacy_data()
    if xdg_any and legacy_any:
        if _has_all_markers(xdg_data_dir(), CORE_DATA_MARKERS):
            return True
        if _has_all_markers(legacy_data_dir(), CORE_DATA_MARKERS):
            return False
        return True
    if xdg_any:
        return True
    return False


def resolve_data_dir():
    override = os.environ.get("CLONEGRAM_DIR")
    if override:
        return os.path.abspath(os.path.expanduser(override))
    if _xdg_data_selected():
        return xdg_data_dir()
    if has_legacy_data():
        return legacy_data_dir()
    return xdg_data_dir()


def data_source():
    if os.environ.get("CLONEGRAM_DIR"):
        return "override"
    if _xdg_data_selected():
        return "xdg"
    if has_legacy_data():
        return "legacy"
    return "xdg"


def data_conflict():
    return has_legacy_data() and has_xdg_data()


def config_conflict():
    legacy = legacy_config_dir()
    xdg = xdg_config_dir()
    return (
        xdg != legacy
        and _has_markers(xdg, CONFIG_MARKERS)
        and _has_markers(legacy, CONFIG_MARKERS)
    )


def env_file():
    return _config_file("env", "CLONEGRAM_ENV_FILE")


def bot_token():
    return _config_file("bot.token", "CLONEGRAM_BOT_TOKEN_FILE")


def tui_file():
    return _config_file("tui.json", "CLONEGRAM_TUI_FILE")


def backup_file():
    return _config_file("backup.json", "CLONEGRAM_BACKUP_FILE")


def user_unit_dir():
    return os.path.join(config_home(), "systemd", "user")
