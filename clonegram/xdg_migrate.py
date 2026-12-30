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
    except OSError:
        return []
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


def _unit_needs_update(text, old_base):
    old_escaped = _escape(old_base)
    for line in text.splitlines():
        if line.startswith("Environment=CLONEGRAM_DIR="):
            value = line[len("Environment=CLONEGRAM_DIR=") :]
            if _unit_value_matches(value, old_base, old_escaped):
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
    if not old_base or old_base == new_base:
        return []
    _escape(old_base)
    _escape(new_base)
    actions = []
    seen = set()
    for directory in _unit_dirs():
        try:
            entries = list(os.scandir(directory))
        except OSError:
            continue
        for entry in entries:
            if not entry.name.endswith(".service"):
                continue
            path = entry.path
            if path in seen:
                continue
            try:
                info = os.lstat(path)
                if not stat.S_ISREG(info.st_mode):
                    continue
                text = Path(path).read_text(encoding="utf-8")
            except (OSError, UnicodeError):
                continue
            if "clonegram" not in text.lower():
                continue
            if not _unit_needs_update(text, old_base):
                continue
            seen.add(path)
            actions.append(
                {
                    "kind": "unit",
                    "path": path,
                    "old": old_base,
                    "new": new_base,
                    "mode": stat.S_IMODE(info.st_mode),
                }
            )
    return sorted(actions, key=lambda item: item["path"])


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
    elif os.path.isfile(legacy_env):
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


def plan():
    old_base = paths.legacy_data_dir()
    new_base = paths.xdg_data_dir()
    actions = []
    if old_base != new_base and os.path.isdir(old_base):
        if paths.has_legacy_data(old_base):
            for source in _entries(old_base, _is_data_file):
                dest = os.path.join(new_base, os.path.basename(source))
                actions.append(_action(source, dest, "data"))
            for source in _entries(old_base, lambda name: name in DATA_DIRS):
                dest = os.path.join(new_base, os.path.basename(source))
                actions.append(_action(source, dest, "data"))
        for source in _entries(old_base, lambda name: name in CACHE_NAMES):
            dest = os.path.join(paths.xdg_cache_dir(), os.path.basename(source))
            actions.append(_action(source, dest, "cache"))

    old_config = paths.legacy_config_dir()
    new_config = paths.xdg_config_dir()
    config_actions = []
    if old_config != new_config and os.path.isdir(old_config):
        for source in _entries(old_config, lambda name: name in CONFIG_NAMES):
            dest = os.path.join(new_config, os.path.basename(source))
            action = _action(source, dest, "config")
            actions.append(action)
            config_actions.append(action)

    legacy_backup = paths.legacy_backup_dir()
    new_backup = paths.backup_dir()
    if (
        os.path.isdir(legacy_backup)
        and not os.path.islink(legacy_backup)
        and not os.path.lexists(os.path.join(old_config, "backup.json"))
        and not os.path.lexists(os.path.join(new_config, "backup.json"))
    ):
        actions.append(_action(legacy_backup, new_backup, "backup"))

    actions.extend(_env_action(old_base, config_actions))
    actions.extend(_unit_actions(old_base, new_base))
    return actions


def _worker_running():
    try:
        return bool(service.pid())
    except Exception:
        return False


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


def _unique_staging(dest):
    parent = os.path.dirname(dest)
    fd, path = tempfile.mkstemp(
        prefix=f".{os.path.basename(dest)}.migrate-",
        suffix=".tmp",
        dir=parent,
    )
    os.close(fd)
    os.unlink(path)
    return path


def _ensure_dest_parent(action):
    dest = action["dest"]
    parent = os.path.dirname(dest)
    group = action["group"]
    if group == "config":
        paths.ensure_private_dir(parent)
    elif group == "data":
        paths.ensure_private_dir(parent)
    elif group == "cache":
        paths.ensure_private_dir(parent)
    else:
        os.makedirs(parent, exist_ok=True)


def _apply_target_mode(path, action):
    target_mode = action.get("target_mode")
    if target_mode is not None:
        os.chmod(path, target_mode)


def _copy_to_staging(source, staging, action):
    if os.path.isdir(source) and not os.path.islink(source):
        shutil.copytree(source, staging, symlinks=True)
    else:
        shutil.copy2(source, staging)
    _apply_target_mode(staging, action)
    _validate_dest(staging, action)


def _move_back(path, target):
    try:
        os.replace(path, target)
        return
    except OSError:
        pass
    os.makedirs(os.path.dirname(target), exist_ok=True)
    staging = _unique_staging(target)
    try:
        if os.path.isdir(path) and not os.path.islink(path):
            shutil.copytree(path, staging, symlinks=True)
        else:
            shutil.copy2(path, staging)
        os.replace(staging, target)
    except BaseException:
        if os.path.lexists(staging):
            _remove_path(staging)
        raise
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
        "snapshot": action.get("snapshot"),
    }
    if keep_legacy:
        staging = _unique_staging(dest)
        installed = False
        try:
            _copy_to_staging(source, staging, action)
            os.replace(staging, dest)
            installed = True
            _validate_dest(dest, action)
        except BaseException:
            if os.path.lexists(staging):
                _remove_path(staging)
            if installed and os.path.lexists(dest):
                _remove_path(dest)
            raise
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

    staging = _unique_staging(dest)
    installed = False
    try:
        _copy_to_staging(source, staging, action)
        os.replace(staging, dest)
        installed = True
        _validate_dest(dest, action)
        fd, tombstone = tempfile.mkstemp(
            prefix=f".{os.path.basename(source)}.migrate-",
            suffix=".old",
            dir=os.path.dirname(source),
        )
        os.close(fd)
        os.unlink(tombstone)
        os.replace(source, tombstone)
    except BaseException:
        if os.path.lexists(staging):
            _remove_path(staging)
        if installed and os.path.lexists(dest):
            _remove_path(dest)
        raise
    record["tombstone"] = tombstone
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
                if os.path.lexists(tombstone) and not os.path.lexists(source):
                    os.replace(tombstone, source)
                elif os.path.lexists(tombstone):
                    errors.append(
                        f"rollback conflict for {source}: "
                        "both source and tombstone exist"
                    )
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
        try:
            if os.path.lexists(tombstone):
                _remove_path(tombstone)
        except OSError as exc:
            errors.append(f"could not remove temporary {tombstone}: {exc}")
    return errors


def _update_env(action):
    path = action["path"]
    try:
        original = Path(path).read_text(encoding="utf-8")
        info = os.lstat(path)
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


def _update_unit(action):
    path = action["path"]
    try:
        previous = Path(path).read_text(encoding="utf-8")
    except OSError:
        return None
    old_base = action["old"]
    new_base = action["new"]
    old_escaped = _escape(old_base)
    new_escaped = _escape(new_base)
    if not _unit_needs_update(previous, old_base):
        return None
    lines = []
    for line in previous.splitlines(True):
        ending = "\n" if line.endswith("\n") else ""
        body = line[:-1] if ending else line
        if body.startswith("Environment=CLONEGRAM_DIR="):
            value = body[len("Environment=CLONEGRAM_DIR=") :]
            if _unit_value_matches(value, old_base, old_escaped):
                body = f"Environment=CLONEGRAM_DIR={new_escaped}"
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
    atomic.atomic_write_text(path, "".join(lines), mode=action["mode"])
    try:
        mode = stat.S_IMODE(os.lstat(path).st_mode)
    except OSError:
        mode = action["mode"]
    return previous, mode


def _replace_unit_path(value, old_base, old_escaped, new_escaped):
    for candidate in (old_base, old_escaped):
        if value == candidate:
            return new_escaped
        if value.startswith(candidate + "/"):
            return new_escaped + value[len(candidate) :]
    return None


def _print_actions(actions, dry_run):
    prefix = "would migrate" if dry_run else "migrate"
    print(f"{prefix}: {len(actions)} item(s)")
    for action in actions:
        if action.get("kind") == "unit":
            print(f"  {action['path']} (update {action['old']} -> {action['new']})")
        elif action.get("kind") == "env":
            keys = ", ".join(action.get("keys") or ("CLONEGRAM_DIR",))
            print(f"  {action['path']} (remove legacy env path overrides: {keys})")
        else:
            print(f"  {action['source']} -> {action['dest']}")


def run(dry_run=False, assume_yes=False, keep_legacy=False):
    try:
        _escape(paths.legacy_data_dir())
        _escape(paths.xdg_data_dir())
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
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
    env_backups = []
    unit_backups = []
    try:
        for action in actions:
            if action.get("kind") in ("env", "unit"):
                continue
            moved.append(_move_action(action, keep_legacy))
        for action in actions:
            if action.get("kind") == "env":
                backup = _update_env(action)
                if backup is not None:
                    env_backups.append((action["path"], backup[0], backup[1]))
            elif action.get("kind") == "unit":
                backup = _update_unit(action)
                if backup is not None:
                    unit_backups.append((action["path"], backup[0], backup[1]))
    except BaseException as exc:
        rollback_errors = []
        for path, previous, mode in reversed(unit_backups):
            try:
                atomic.atomic_write_text(path, previous, mode=mode)
            except OSError as error:
                rollback_errors.append(f"restore {path} failed: {error}")
        for path, previous, mode in reversed(env_backups):
            try:
                atomic.atomic_write_text(path, previous, mode=mode)
            except OSError as error:
                rollback_errors.append(f"restore {path} failed: {error}")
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
    if unit_backups:
        ok, detail = _daemon_reload()
        if not ok:
            print(
                f"warning: systemctl --user daemon-reload failed: {detail}",
                file=sys.stderr,
            )
    print(f"migrated: {len(actions)} item(s)")
    return 0
