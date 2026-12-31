import fcntl
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

from . import atomic, paths, service, systemd_units

CONFIG_NAMES = ("env", "bot.token", "tui.json", "backup.json")
DATA_FILES = (
    "forward-state.json",
    "worker.pid",
    "worker.lock",
    "parts2-manifest.json",
    "dest-topics.json",
    "signatures.json",
    "full-raw.json",
    "source-topics.json",
    "topics-manifest.json",
    "chats.json",
    "forward-run.log",
    "pause",
    "paused",
    "auth-paused",
    "tdl-auth.lock",
    "alert-state.json",
    "worker-state.json",
    "topic-sizes.json",
    "excluded-long.json",
    "excluded-filler.json",
)
DATA_DIRS = ("parts2", "forward-logs")
CORE_DATA_FILES = ("forward-state.json", "parts2-manifest.json")
CACHE_NAMES = ("parts2-units.json",)
JSON_STATE_FILES = (
    "forward-state.json",
    "parts2-manifest.json",
    "dest-topics.json",
    "source-topics.json",
    "topics-manifest.json",
    "signatures.json",
    "worker-state.json",
    "alert-state.json",
)
ENV_PATH_KEYS = (
    "CLONEGRAM_DIR",
    "CLONEGRAM_ENV_FILE",
    "CLONEGRAM_BOT_TOKEN_FILE",
    "CLONEGRAM_TUI_FILE",
    "CLONEGRAM_BACKUP_FILE",
)
SECRET_CONFIG_NAMES = ("env", "bot.token")


def _is_data_file(name):
    if name in DATA_FILES:
        return True
    if (
        name.startswith("forward-run.log.")
        and name[len("forward-run.log.") :].isdigit()
    ):
        return True
    if name.startswith("deep-verify-") and name.endswith(".json"):
        return True
    return False


def _entries(directory, matcher):
    try:
        entries = list(os.scandir(directory))
    except FileNotFoundError:
        return []
    except OSError as exc:
        raise OSError(f"cannot read directory {directory}: {exc}") from exc
    result = []
    for entry in entries:
        if not matcher(entry.name):
            continue
        try:
            if not (
                entry.is_symlink()
                or entry.is_file(follow_symlinks=False)
                or entry.is_dir(follow_symlinks=False)
            ):
                continue
        except OSError:
            continue
        result.append(entry.path)
    return sorted(result)


def _snapshot(path):
    info = os.lstat(path)
    if stat.S_ISLNK(info.st_mode):
        raise OSError(f"symbolic link not supported: {path}")
    mode = stat.S_IMODE(info.st_mode)
    if stat.S_ISDIR(info.st_mode):
        files = 0
        size = 0
        stack = [path]
        while stack:
            current = stack.pop()
            try:
                entries = list(os.scandir(current))
            except OSError as exc:
                raise OSError(f"cannot read directory {current}: {exc}") from exc
            for entry in entries:
                item = os.lstat(entry.path)
                if stat.S_ISLNK(item.st_mode):
                    raise OSError(f"symbolic link not supported: {entry.path}")
                if stat.S_ISDIR(item.st_mode):
                    stack.append(entry.path)
                elif stat.S_ISREG(item.st_mode):
                    files += 1
                    size += item.st_size
                else:
                    raise OSError(f"unsupported file type: {entry.path}")
        return {
            "kind": "dir",
            "files": files,
            "size": size,
            "mode": mode,
        }
    if stat.S_ISREG(info.st_mode):
        return {"kind": "file", "size": info.st_size, "mode": mode}
    raise OSError(f"unsupported file type: {path}")


def _action(source, dest, group, conflict=False):
    snapshot = _snapshot(source)
    target_mode = None
    if group == "config" and os.path.basename(source) in SECRET_CONFIG_NAMES:
        target_mode = 0o600
    elif group == "backup" and snapshot["kind"] == "dir":
        target_mode = 0o700
    return {
        "source": str(source),
        "dest": str(dest),
        "group": group,
        "conflict": conflict or os.path.lexists(str(dest)),
        "snapshot": snapshot,
        "target_mode": target_mode,
    }


def _unit_dirs():
    dirs = []
    legacy = os.path.join(paths.home_dir(), ".config", "systemd", "user")
    current = paths.user_unit_dir()
    for directory in (current, legacy):
        if directory not in dirs:
            dirs.append(directory)
    return dirs


def _escape(value):
    return systemd_units.escape_value(value, "base")


def _unit_value_matches(value, old_base, old_escaped, allow_suffix=False):
    for candidate in (old_base, old_escaped):
        if value == candidate:
            return True
        if allow_suffix and value.startswith(candidate + "/"):
            return True
    return False


def _unit_env_assignment(line):
    if not line.startswith("Environment="):
        return None
    raw = line[len("Environment=") :]
    if raw.startswith('"') and raw.endswith('"') and len(raw) >= 2:
        raw = raw[1:-1]
    raw = raw.replace('\\"', '"').replace("\\\\", "\\")
    key, sep, value = raw.partition("=")
    if not sep:
        return None
    return key.strip(), value


def _unit_env_targets(old_base, new_base):
    old_config = paths.legacy_config_dir()
    new_config = paths.xdg_config_dir()
    pairs = {
        "CLONEGRAM_DIR": (old_base, new_base),
        "CLONEGRAM_ENV_FILE": (
            os.path.join(old_config, "env"),
            os.path.join(new_config, "env"),
        ),
        "CLONEGRAM_BOT_TOKEN_FILE": (
            os.path.join(old_config, "bot.token"),
            os.path.join(new_config, "bot.token"),
        ),
        "CLONEGRAM_TUI_FILE": (
            os.path.join(old_config, "tui.json"),
            os.path.join(new_config, "tui.json"),
        ),
        "CLONEGRAM_BACKUP_FILE": (
            os.path.join(old_config, "backup.json"),
            os.path.join(new_config, "backup.json"),
        ),
    }
    targets = {}
    for key, (old_value, new_value) in pairs.items():
        old_abs = os.path.abspath(old_value)
        new_abs = os.path.abspath(new_value)
        if old_abs != new_abs:
            targets[key] = (old_abs, new_abs)
    return targets


def _unit_needs_update(text, old_base, new_base):
    old_escaped = _escape(old_base)
    targets = _unit_env_targets(old_base, new_base)
    for line in text.splitlines():
        assignment = _unit_env_assignment(line)
        if assignment is not None:
            key, value = assignment
            if key in targets:
                old_value, _new_value = targets[key]
                if _unit_value_matches(value, old_value, _escape(old_value)):
                    return True
        elif line.startswith("StandardOutput=append:"):
            value = line[len("StandardOutput=append:") :]
            if _unit_value_matches(value, old_base, old_escaped, True):
                return True
        elif line.startswith("StandardError=append:"):
            value = line[len("StandardError=append:") :]
            if _unit_value_matches(value, old_base, old_escaped, True):
                return True
    return False


def _unit_actions(old_base, new_base):
    _escape(old_base)
    _escape(new_base)
    targets = _unit_env_targets(old_base, new_base)
    if not targets and old_base == new_base:
        return []
    actions = []
    seen = set()
    legacy_dir = os.path.join(paths.home_dir(), ".config", "systemd", "user")
    current_dir = paths.user_unit_dir()
    moving = current_dir != legacy_dir
    moved_names = set()
    for directory in _unit_dirs():
        try:
            entries = list(os.scandir(directory))
        except FileNotFoundError:
            continue
        except OSError as exc:
            raise OSError(f"cannot read unit directory {directory}: {exc}") from exc
        for entry in entries:
            if not entry.name.endswith((".service", ".timer")):
                continue
            path = entry.path
            if path in seen:
                continue
            try:
                info = os.lstat(path)
                if not stat.S_ISREG(info.st_mode):
                    continue
            except OSError as exc:
                raise OSError(f"cannot read unit {path}: {exc}") from exc
            try:
                text = Path(path).read_text(encoding="utf-8")
            except (OSError, UnicodeError) as exc:
                raise OSError(f"cannot read unit {path}: {exc}") from exc
            needs_update = _unit_needs_update(text, old_base, new_base)
            related = (
                entry.name.lower().startswith("clonegram")
                or "clonegram" in text.lower()
            )
            if not related and not needs_update:
                continue
            target = path
            if directory == legacy_dir and moving:
                target = os.path.join(current_dir, entry.name)
                if os.path.lexists(target):
                    raise OSError(f"unit conflict: both {path} and {target} exist")
                moved_names.add(entry.name)
            elif not needs_update:
                continue
            seen.add(path)
            actions.append(
                {
                    "kind": "unit",
                    "path": target,
                    "source_path": path,
                    "old": old_base,
                    "new": new_base,
                    "mode": stat.S_IMODE(info.st_mode),
                    "update": needs_update,
                }
            )
    if moving and moved_names and os.path.isdir(legacy_dir):
        try:
            wants_entries = list(os.scandir(legacy_dir))
        except OSError as exc:
            raise OSError(f"cannot read unit directory {legacy_dir}: {exc}") from exc
        for wants in sorted(wants_entries, key=lambda item: item.name):
            if not wants.is_dir(follow_symlinks=False):
                continue
            if not wants.name.endswith(".wants"):
                continue
            try:
                links = list(os.scandir(wants.path))
            except OSError as exc:
                raise OSError(
                    f"cannot read unit directory {wants.path}: {exc}"
                ) from exc
            for link in links:
                if not link.is_symlink():
                    continue
                try:
                    link_target = os.readlink(link.path)
                except OSError as exc:
                    raise OSError(f"cannot read unit link {link.path}: {exc}") from exc
                if os.path.basename(link_target) not in moved_names:
                    continue
                dest = os.path.join(current_dir, wants.name, link.name)
                if os.path.lexists(dest):
                    raise OSError(f"unit conflict: both {link.path} and {dest} exist")
                actions.append(
                    {
                        "kind": "unit_link",
                        "source": link.path,
                        "dest": dest,
                        "link_target": link_target,
                    }
                )
    return sorted(actions, key=lambda item: item.get("path") or item["dest"])


def _env_targets(old_base):
    old_config = paths.legacy_config_dir()
    return {
        "CLONEGRAM_DIR": os.path.abspath(old_base),
        "CLONEGRAM_ENV_FILE": os.path.abspath(os.path.join(old_config, "env")),
        "CLONEGRAM_BOT_TOKEN_FILE": os.path.abspath(
            os.path.join(old_config, "bot.token")
        ),
        "CLONEGRAM_TUI_FILE": os.path.abspath(os.path.join(old_config, "tui.json")),
        "CLONEGRAM_BACKUP_FILE": os.path.abspath(
            os.path.join(old_config, "backup.json")
        ),
    }


def _env_value_matches(key, value, targets):
    expected = targets.get(key)
    if not expected:
        return False
    raw = value.strip()
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in "\"'":
        raw = raw[1:-1]
    if not raw:
        return False
    candidate = os.path.abspath(os.path.expanduser(raw))
    return candidate == expected


def _legacy_env_keys(lines, old_base):
    targets = _env_targets(old_base)
    keys = []
    for line in lines:
        key, sep, value = line.strip().partition("=")
        key = key.strip()
        if sep and key in targets and _env_value_matches(key, value, targets):
            keys.append(key)
    return keys


def _regular_file(path):
    try:
        info = os.lstat(path)
    except OSError:
        return None
    return info if stat.S_ISREG(info.st_mode) else None


def _env_action(old_base, config_actions):
    moved = {
        action["source"]: action["dest"]
        for action in config_actions
        if os.path.basename(action["source"]) == "env"
    }
    candidates = []
    legacy_env = os.path.join(paths.legacy_config_dir(), "env")
    xdg_env = os.path.join(paths.xdg_config_dir(), "env")
    if legacy_env in moved:
        candidates.append((legacy_env, moved[legacy_env]))
    elif _regular_file(legacy_env):
        candidates.append((legacy_env, legacy_env))
    if xdg_env != legacy_env and _regular_file(xdg_env):
        candidates.append((xdg_env, xdg_env))
    actions = []
    seen = set()
    for source, target in candidates:
        if target in seen:
            continue
        seen.add(target)
        try:
            lines = Path(source).read_text(encoding="utf-8").splitlines()
            info = os.lstat(source)
        except (OSError, UnicodeError):
            continue
        keys = _legacy_env_keys(lines, old_base)
        if not keys:
            continue
        actions.append(
            {
                "kind": "env",
                "path": target,
                "legacy_base": old_base,
                "keys": keys,
                "mode": stat.S_IMODE(info.st_mode),
            }
        )
    return actions


def _read_backup_settings(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError):
        return False, None
    if not isinstance(data, dict):
        return False, None
    raw = data.get("dir")
    if isinstance(raw, str) and raw.strip():
        return True, os.path.abspath(os.path.expanduser(raw.strip()))
    return False, None


def _backup_plan(old_config, new_config, config_actions):
    legacy_backup = paths.legacy_backup_dir()
    new_backup = paths.backup_dir()
    if os.path.islink(legacy_backup):
        raise OSError(f"symbolic link not supported: {legacy_backup}")
    legacy_exists = os.path.isdir(legacy_backup)
    legacy_abs = os.path.abspath(legacy_backup)
    new_abs = os.path.abspath(new_backup)
    settings_path = None
    parse_path = None
    backup_action = next(
        (
            action
            for action in config_actions
            if os.path.basename(action["source"]) == "backup.json"
        ),
        None,
    )
    if backup_action is not None:
        parse_path = backup_action["source"]
        settings_path = backup_action["dest"]
    else:
        for candidate in (
            os.path.join(new_config, "backup.json"),
            os.path.join(old_config, "backup.json"),
        ):
            if _regular_file(candidate):
                parse_path = candidate
                settings_path = candidate
                break
    valid, configured = (
        _read_backup_settings(parse_path) if parse_path is not None else (False, None)
    )
    actions = []
    if valid and configured is not None:
        if configured == legacy_abs:
            if legacy_exists:
                actions.append(_action(legacy_backup, new_backup, "backup"))
            info = _regular_file(parse_path) if parse_path is not None else None
            if settings_path is not None and info is not None:
                actions.append(
                    {
                        "kind": "backup_config",
                        "path": settings_path,
                        "old_dir": legacy_abs,
                        "new_dir": new_abs,
                        "mode": stat.S_IMODE(info.st_mode),
                    }
                )
        return actions
    if legacy_exists:
        actions.append(_action(legacy_backup, new_backup, "backup"))
    return actions


def plan():
    old_base = paths.legacy_data_dir()
    new_base = paths.xdg_data_dir()
    old_config = paths.legacy_config_dir()
    new_config = paths.xdg_config_dir()
    for root in (old_base, old_config, new_base, new_config):
        if os.path.islink(root):
            raise OSError(f"symbolic link not supported: {root}")
    for config_root in (old_config, new_config):
        env_path = os.path.join(config_root, "env")
        if os.path.islink(env_path):
            raise OSError(f"symbolic link not supported: {env_path}")
    if (
        old_base != new_base
        and paths.has_legacy_data(old_base)
        and paths.has_xdg_data(new_base)
    ):
        raise OSError(
            "conflict: both legacy and XDG data directories exist: "
            f"{old_base} and {new_base}"
        )

    actions = []
    if old_base != new_base and os.path.isdir(old_base):
        if paths.has_legacy_data(old_base):
            entries = _entries(old_base, _is_data_file)
            regular = [
                source
                for source in entries
                if os.path.basename(source) not in CORE_DATA_FILES
            ]
            core = [
                source
                for source in entries
                if os.path.basename(source) in CORE_DATA_FILES
            ]
            for source in regular:
                dest = os.path.join(new_base, os.path.basename(source))
                actions.append(_action(source, dest, "data"))
            for source in _entries(old_base, lambda name: name in DATA_DIRS):
                dest = os.path.join(new_base, os.path.basename(source))
                actions.append(_action(source, dest, "data"))
            for source in core:
                dest = os.path.join(new_base, os.path.basename(source))
                actions.append(_action(source, dest, "data"))
        for source in _entries(old_base, lambda name: name in CACHE_NAMES):
            dest = os.path.join(paths.xdg_cache_dir(), os.path.basename(source))
            actions.append(_action(source, dest, "cache"))

    config_actions = []
    if old_config != new_config and os.path.isdir(old_config):
        for source in _entries(old_config, lambda name: name in CONFIG_NAMES):
            dest = os.path.join(new_config, os.path.basename(source))
            action = _action(source, dest, "config")
            actions.append(action)
            config_actions.append(action)

    actions.extend(_backup_plan(old_config, new_config, config_actions))
    actions.extend(_env_action(old_base, config_actions))
    actions.extend(_unit_actions(old_base, new_base))
    return actions


def _pid_file_running(path):
    try:
        with open(path, encoding="utf-8") as handle:
            value = int(handle.read().strip())
    except (OSError, ValueError):
        return False
    return value > 0 and service.is_worker_pid(value)


def _lock_held(path):
    if not os.path.exists(path):
        return False
    try:
        fd = os.open(path, os.O_RDWR)
    except OSError:
        return True
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return True
        fcntl.flock(fd, fcntl.LOCK_UN)
        return False
    finally:
        os.close(fd)


def _worker_running():
    try:
        bases = {
            paths.legacy_data_dir(),
            paths.xdg_data_dir(),
            os.path.dirname(paths.PID),
        }
        for base in bases:
            if _pid_file_running(os.path.join(base, "worker.pid")):
                return True
            if _lock_held(os.path.join(base, "worker.lock")):
                return True
        if service.systemd_active() or service.tmux_active():
            return True
        return False
    except Exception:
        return True


def _daemon_reload():
    try:
        proc = subprocess.run(
            ["systemctl", "--user", "daemon-reload"],
            capture_output=True,
            text=True,
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return False, str(exc)
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or f"rc={proc.returncode}").strip()
        return False, detail
    return True, ""


def _validate_json(path, name):
    if name not in JSON_STATE_FILES:
        return
    try:
        with open(path, encoding="utf-8") as handle:
            json.load(handle)
    except (OSError, ValueError) as exc:
        raise OSError(f"invalid JSON in {path}: {exc}") from exc


def _expected_mode(action):
    if action.get("target_mode") is not None:
        return action["target_mode"]
    snapshot = action.get("snapshot")
    return snapshot["mode"] if snapshot else None


def _validate_dest(dest, action):
    snapshot = action.get("snapshot")
    if snapshot is None:
        return
    current = _snapshot(dest)
    expected_mode = _expected_mode(action)
    if current["kind"] != snapshot["kind"] or (
        expected_mode is not None and current["mode"] != expected_mode
    ):
        raise OSError(f"migration verification failed for {dest}")
    if current["kind"] == "dir":
        if current["size"] != snapshot["size"] or current["files"] != snapshot["files"]:
            raise OSError(f"migration verification failed for {dest}")
    elif current["size"] != snapshot["size"]:
        raise OSError(f"migration verification failed for {dest}")
    _validate_json(dest, os.path.basename(dest))


def _remove_path(path):
    if os.path.isdir(path) and not os.path.islink(path):
        shutil.rmtree(path)
    else:
        os.unlink(path)


def _make_staging_dir(dest):
    parent = os.path.dirname(dest)
    return tempfile.mkdtemp(
        prefix=f".{os.path.basename(dest)}.migrate-",
        suffix=".tmp",
        dir=parent,
    )


def _ensure_dest_parent(action):
    dest = action["dest"]
    parent = os.path.dirname(dest)
    group = action["group"]
    if group in ("config", "data", "cache"):
        paths.ensure_private_dir(parent)
    else:
        if not os.path.isdir(parent):
            os.makedirs(parent, mode=0o700, exist_ok=True)
            try:
                os.chmod(parent, 0o700)
            except OSError:
                pass


def _apply_target_mode(path, action):
    target_mode = action.get("target_mode")
    if target_mode is not None:
        os.chmod(path, target_mode)


def _copy_to_staging(source, staging_dir, action):
    payload = os.path.join(staging_dir, "payload")
    if os.path.isdir(source) and not os.path.islink(source):
        shutil.copytree(source, payload, symlinks=True)
    else:
        shutil.copy2(source, payload)
    _apply_target_mode(payload, action)
    _validate_dest(payload, action)
    return payload


def _move_back(path, target):
    try:
        os.replace(path, target)
        return
    except OSError:
        pass
    os.makedirs(os.path.dirname(target), exist_ok=True)
    staging_dir = _make_staging_dir(target)
    payload = os.path.join(staging_dir, "payload")
    try:
        if os.path.isdir(path) and not os.path.islink(path):
            shutil.copytree(path, payload, symlinks=True)
        else:
            shutil.copy2(path, payload)
        os.replace(payload, target)
    finally:
        if os.path.lexists(staging_dir):
            _remove_path(staging_dir)
    _remove_path(path)


def _move_action(action, keep_legacy):
    source, dest = action["source"], action["dest"]
    _ensure_dest_parent(action)
    record = {
        "source": source,
        "dest": dest,
        "group": action.get("group"),
        "copied": False,
        "tombstone": None,
        "tombstone_dir": None,
        "snapshot": action.get("snapshot"),
    }
    if keep_legacy:
        staging_dir = _make_staging_dir(dest)
        installed = False
        try:
            payload = _copy_to_staging(source, staging_dir, action)
            os.replace(payload, dest)
            installed = True
            _validate_dest(dest, action)
        except BaseException:
            if installed and os.path.lexists(dest):
                _remove_path(dest)
            raise
        finally:
            if os.path.lexists(staging_dir):
                _remove_path(staging_dir)
        record["copied"] = True
        return record

    moved = False
    try:
        os.replace(source, dest)
        moved = True
    except OSError:
        moved = False
    if moved:
        try:
            _apply_target_mode(dest, action)
            _validate_dest(dest, action)
        except BaseException:
            if os.path.lexists(dest):
                try:
                    _move_back(dest, source)
                except OSError:
                    pass
            raise
        return record

    staging_dir = _make_staging_dir(dest)
    holder_dir = None
    installed = False
    try:
        payload = _copy_to_staging(source, staging_dir, action)
        os.replace(payload, dest)
        installed = True
        _validate_dest(dest, action)
        holder_dir = tempfile.mkdtemp(
            prefix=f".{os.path.basename(source)}.migrate-",
            suffix=".old",
            dir=os.path.dirname(source),
        )
        tombstone = os.path.join(holder_dir, "payload")
        os.replace(source, tombstone)
    except BaseException:
        if installed and os.path.lexists(dest):
            _remove_path(dest)
        if holder_dir is not None and os.path.lexists(holder_dir):
            _remove_path(holder_dir)
        raise
    finally:
        if os.path.lexists(staging_dir):
            _remove_path(staging_dir)
    record["tombstone"] = tombstone
    record["tombstone_dir"] = holder_dir
    return record


def _rollback_moves(done):
    errors = []
    for record in reversed(done):
        source = record["source"]
        dest = record["dest"]
        copied = record["copied"]
        tombstone = record.get("tombstone")
        try:
            if copied:
                if os.path.lexists(dest):
                    _remove_path(dest)
            elif tombstone:
                if os.path.lexists(dest):
                    _remove_path(dest)
                conflict = False
                if os.path.lexists(tombstone) and not os.path.lexists(source):
                    os.replace(tombstone, source)
                elif os.path.lexists(tombstone):
                    conflict = True
                    errors.append(
                        f"rollback conflict for {source}: "
                        "both source and tombstone exist"
                    )
                holder = record.get("tombstone_dir")
                if not conflict and holder and os.path.lexists(holder):
                    _remove_path(holder)
            elif os.path.lexists(dest) and not os.path.lexists(source):
                _move_back(dest, source)
            snapshot = record.get("snapshot")
            if snapshot and os.path.lexists(source):
                try:
                    os.chmod(source, snapshot["mode"])
                except OSError:
                    pass
            if record.get("group") in ("config", "data", "cache"):
                parent = os.path.dirname(dest)
                try:
                    os.rmdir(parent)
                except OSError:
                    pass
        except OSError as exc:
            errors.append(f"rollback failed for {source}: {exc}")
    return errors


def _cleanup_tombstones(done):
    errors = []
    for record in done:
        tombstone = record.get("tombstone")
        if not tombstone:
            continue
        holder = record.get("tombstone_dir")
        try:
            if holder and os.path.lexists(holder):
                _remove_path(holder)
            elif os.path.lexists(tombstone):
                _remove_path(tombstone)
        except OSError as exc:
            errors.append(f"could not remove temporary {tombstone}: {exc}")
    return errors


def _read_regular_text(path):
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise OSError(f"not a regular file: {path}")
        with os.fdopen(fd, "r", encoding="utf-8") as handle:
            fd = -1
            return handle.read(), info
    finally:
        if fd >= 0:
            os.close(fd)


def _update_env(action):
    path = action["path"]
    try:
        original, info = _read_regular_text(path)
    except (OSError, UnicodeError):
        return None
    targets = _env_targets(action["legacy_base"])
    lines = original.splitlines()
    keep = []
    changed = False
    for line in lines:
        key, sep, value = line.strip().partition("=")
        key = key.strip()
        if sep and key in targets and _env_value_matches(key, value, targets):
            changed = True
            continue
        keep.append(line)
    if not changed:
        return None
    new_text = "\n".join(keep)
    if original.endswith("\n") and new_text:
        new_text += "\n"
    atomic.atomic_write_text(path, new_text, mode=0o600)
    return original, stat.S_IMODE(info.st_mode)


def _update_backup_config(action):
    path = action["path"]
    try:
        original, info = _read_regular_text(path)
        data = json.loads(original)
    except (OSError, UnicodeError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    raw = data.get("dir")
    if not isinstance(raw, str):
        return None
    current = os.path.abspath(os.path.expanduser(raw.strip()))
    if current != action["old_dir"]:
        return None
    data["dir"] = action["new_dir"]
    atomic.atomic_write_json(
        path,
        data,
        mode=0o600,
        indent=2,
        ensure_ascii=False,
    )
    return original, stat.S_IMODE(info.st_mode)


def _restore_update(kind, action, previous, mode):
    path = action["path"]
    if kind == "unit":
        source_path = action.get("source_path", path)
        if source_path != path:
            os.makedirs(os.path.dirname(source_path), exist_ok=True)
            atomic.atomic_write_text(source_path, previous, mode=mode)
            if os.path.lexists(path):
                os.unlink(path)
            return
    atomic.atomic_write_text(path, previous, mode=mode)


def _update_unit(action):
    path = action["path"]
    source_path = action.get("source_path", path)
    try:
        previous, info = _read_regular_text(source_path)
    except (OSError, UnicodeError):
        return None
    old_base = action["old"]
    new_base = action["new"]
    old_escaped = _escape(old_base)
    new_escaped = _escape(new_base)
    if not _unit_needs_update(previous, old_base, new_base) and source_path == path:
        return None
    targets = _unit_env_targets(old_base, new_base)
    lines = []
    for line in previous.splitlines(True):
        ending = "\n" if line.endswith("\n") else ""
        body = line[:-1] if ending else line
        assignment = _unit_env_assignment(body)
        if assignment is not None:
            key, value = assignment
            if key in targets:
                old_value, new_value = targets[key]
                if _unit_value_matches(value, old_value, _escape(old_value)):
                    body = "Environment=" + systemd_units.env_assignment(
                        key, new_value, key
                    )
        elif body.startswith("StandardOutput=append:"):
            value = body[len("StandardOutput=append:") :]
            replaced = _replace_unit_path(value, old_base, old_escaped, new_escaped)
            if replaced is not None:
                body = f"StandardOutput=append:{replaced}"
        elif body.startswith("StandardError=append:"):
            value = body[len("StandardError=append:") :]
            replaced = _replace_unit_path(value, old_base, old_escaped, new_escaped)
            if replaced is not None:
                body = f"StandardError=append:{replaced}"
        lines.append(body + ending)
    text = "".join(lines)
    if source_path != path:
        parent = os.path.dirname(path)
        if not os.path.isdir(parent):
            os.makedirs(parent, mode=0o755, exist_ok=True)
            try:
                os.chmod(parent, 0o755)
            except OSError:
                pass
        if os.path.lexists(path):
            raise OSError(f"unit conflict: both {source_path} and {path} exist")
        atomic.atomic_write_text(path, text, mode=action["mode"])
        try:
            os.unlink(source_path)
        except OSError:
            try:
                os.unlink(path)
            except OSError:
                pass
            raise
    else:
        atomic.atomic_write_text(path, text, mode=action["mode"])
    return previous, stat.S_IMODE(info.st_mode)


def _replace_unit_path(value, old_base, old_escaped, new_escaped):
    for candidate in (old_base, old_escaped):
        if value == candidate:
            return new_escaped
        if value.startswith(candidate + "/"):
            return new_escaped + value[len(candidate) :]
    return None


def _move_unit_link(action):
    source = action["source"]
    dest = action["dest"]
    link_target = action["link_target"]
    parent = os.path.dirname(dest)
    if not os.path.isdir(parent):
        os.makedirs(parent, mode=0o755, exist_ok=True)
        try:
            os.chmod(parent, 0o755)
        except OSError:
            pass
    if os.path.lexists(dest):
        raise OSError(f"unit conflict: both {source} and {dest} exist")
    os.symlink(link_target, dest)
    try:
        os.unlink(source)
    except OSError:
        try:
            os.unlink(dest)
        except OSError:
            pass
        raise


def _leftover_migration_artifacts():
    roots = {
        paths.legacy_data_dir(),
        paths.legacy_config_dir(),
        paths.xdg_data_dir(),
        paths.xdg_config_dir(),
        paths.xdg_cache_dir(),
        paths.data_home(),
        os.path.dirname(paths.legacy_backup_dir()),
    }
    found = []
    for root in sorted(roots):
        if not os.path.isdir(root) or os.path.islink(root):
            continue
        try:
            entries = list(os.scandir(root))
        except OSError:
            continue
        for entry in entries:
            if ".migrate-" in entry.name and entry.name.endswith((".tmp", ".old")):
                found.append(entry.path)
    return sorted(found)


def _print_actions(actions, dry_run):
    prefix = "would migrate" if dry_run else "migrate"
    print(f"{prefix}: {len(actions)} item(s)")
    for action in actions:
        kind = action.get("kind")
        if kind == "unit":
            source_path = action.get("source_path", action["path"])
            if source_path != action["path"]:
                detail = (
                    f"update {action['old']} -> {action['new']}"
                    if action.get("update")
                    else "move"
                )
                print(f"  {source_path} -> {action['path']} ({detail})")
            else:
                print(f"  {action['path']} (update {action['old']} -> {action['new']})")
        elif kind == "unit_link":
            print(f"  {action['source']} -> {action['dest']} (enable link)")
        elif kind == "env":
            keys = ", ".join(action.get("keys") or ("CLONEGRAM_DIR",))
            print(f"  {action['path']} (remove legacy env path overrides: {keys})")
        elif kind == "backup_config":
            print(
                f"  {action['path']} (backup dir "
                f"{action['old_dir']} -> {action['new_dir']})"
            )
        else:
            print(f"  {action['source']} -> {action['dest']}")


def run(dry_run=False, assume_yes=False, keep_legacy=False):
    try:
        _escape(paths.legacy_data_dir())
        _escape(paths.xdg_data_dir())
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    leftovers = _leftover_migration_artifacts()
    if leftovers:
        print(
            "error: incomplete previous migration artifacts found: "
            + ", ".join(leftovers),
            file=sys.stderr,
        )
        return 1
    try:
        actions = plan()
    except OSError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    if not actions:
        print("nothing to migrate")
        return 0
    conflicts = [action for action in actions if action.get("conflict")]
    if conflicts:
        _print_actions(conflicts, dry_run)
        for action in conflicts:
            print(
                f"error: conflict: destination exists: {action['dest']}",
                file=sys.stderr,
            )
        return 1
    _print_actions(actions, dry_run)
    if dry_run:
        return 0
    if _worker_running():
        print(
            "error: worker is running; stop it before migrating data "
            "(clonegram pause --wait / clonegram stop)",
            file=sys.stderr,
        )
        return 1
    if not assume_yes:
        try:
            answer = input(f"migrate {len(actions)} item(s)? [y/N] ")
        except EOFError:
            print("use -y to confirm without a TTY", file=sys.stderr)
            return 2
        if answer.strip().lower() not in ("y", "yes"):
            print("canceled")
            return 0
    moved = []
    link_moves = []
    updates = []
    try:
        for action in actions:
            kind = action.get("kind")
            if kind in ("env", "unit", "backup_config", "unit_link"):
                if kind == "unit_link":
                    _move_unit_link(action)
                    link_moves.append(action)
                continue
            moved.append(_move_action(action, keep_legacy))
        for action in actions:
            kind = action.get("kind")
            if kind == "env":
                backup = _update_env(action)
            elif kind == "backup_config":
                backup = _update_backup_config(action)
            elif kind == "unit":
                backup = _update_unit(action)
            else:
                continue
            if backup is not None:
                updates.append((kind, action, backup[0], backup[1]))
    except BaseException as exc:
        rollback_errors = []
        for kind, action, previous, mode in reversed(updates):
            try:
                _restore_update(kind, action, previous, mode)
            except OSError as error:
                rollback_errors.append(f"restore {action['path']} failed: {error}")
        for action in reversed(link_moves):
            source = action["source"]
            dest = action["dest"]
            try:
                if os.path.lexists(dest):
                    os.unlink(dest)
                parent = os.path.dirname(source)
                if not os.path.isdir(parent):
                    os.makedirs(parent, exist_ok=True)
                os.symlink(action["link_target"], source)
            except OSError as error:
                rollback_errors.append(f"restore {source} failed: {error}")
        rollback_errors.extend(_rollback_moves(moved))
        for action in actions:
            if action.get("group") in ("config", "data", "cache"):
                try:
                    os.rmdir(os.path.dirname(action["dest"]))
                except OSError:
                    pass
        for message in rollback_errors:
            print(f"warning: {message}", file=sys.stderr)
        if isinstance(exc, (OSError, ValueError)):
            print(f"error: migration failed: {exc}", file=sys.stderr)
            return 1
        raise
    for message in _cleanup_tombstones(moved):
        print(f"warning: {message}", file=sys.stderr)
    if any(kind == "unit" for kind, _action, _prev, _mode in updates):
        ok, detail = _daemon_reload()
        if not ok:
            print(
                f"warning: systemctl --user daemon-reload failed: {detail}",
                file=sys.stderr,
            )
    print(f"migrated: {len(actions)} item(s)")
    return 0
