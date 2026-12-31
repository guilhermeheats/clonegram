import errno
import fcntl
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tarfile
import time
import zlib
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from . import __version__ as VERSION
from . import paths, systemd_units
from .atomic import atomic_write_json
from .state import part_matches

CONFIG_DIR = paths.config_dir()
SETTINGS_PATH = paths.backup_file()
DEFAULT_DIR = paths.backup_dir()
UNIT_DIR = paths.user_unit_dir()
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SERVICE_TEMPLATE = systemd_units.template("clonegram-backup.service")
TIMER_TEMPLATE = systemd_units.template("clonegram-backup.timer")

DEFAULTS = {
    "enabled": False,
    "dir": DEFAULT_DIR,
    "keep": 14,
    "include_raw": True,
}
REQUIRED_FILES = ("forward-state.json", "parts2-manifest.json")
OPTIONAL_FILES = (
    "dest-topics.json",
    "source-topics.json",
    "topics-manifest.json",
    "chats.json",
    "signatures.json",
    "topic-sizes.json",
    "excluded-long.json",
    "excluded-filler.json",
)
RAW_FILE = "full-raw.json"
PARTS_DIR = "parts2"
PREFIX = "clonegram-backup-"
LOCK_NAME = ".clonegram-backup.lock"
ARCHIVE_RE = re.compile(r"^clonegram-backup-\d{8}-\d{6}\.tar\.gz$")
META_NAME = "backup-meta.json"
EXCLUDED = (
    "XDG config dir (token, env, tui.json, backup.json)",
    "bot.token",
    "env",
    ".env",
    "forward-logs",
    "tmp",
    ".git",
)


def settings_path():
    return paths.backup_file()


def _int(value, default):
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return number if number >= 1 else default


def _default_dir():
    if paths.data_source() == "legacy":
        settings = os.path.join(paths.legacy_config_dir(), "backup.json")
        try:
            with open(settings, encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError):
            data = {}
        raw = data.get("dir") if isinstance(data, dict) else None
        if not (isinstance(raw, str) and raw.strip()):
            return paths.legacy_backup_dir()
    return paths.backup_dir()


def _normalize(data):
    data = data if isinstance(data, dict) else {}
    directory = str(data.get("dir") or _default_dir()).strip()
    return {
        "enabled": bool(data.get("enabled", DEFAULTS["enabled"])),
        "dir": os.path.abspath(os.path.expanduser(directory or _default_dir())),
        "keep": _int(data.get("keep"), DEFAULTS["keep"]),
        "include_raw": bool(data.get("include_raw", DEFAULTS["include_raw"])),
    }


def load_settings(path=None):
    try:
        with open(path or settings_path(), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        data = {}
    return _normalize(data)


def save_settings(values, path=None):
    current = load_settings(path)
    current.update({key: values[key] for key in DEFAULTS if key in values})
    data = _normalize(current)
    target = path or settings_path()
    parent = os.path.dirname(os.path.abspath(target))
    if parent == os.path.abspath(paths.config_dir()):
        paths.ensure_private_dir(parent)
    atomic_write_json(
        target,
        data,
        mode=0o600,
        indent=2,
        ensure_ascii=False,
    )
    return data


def _validate_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as exc:
        raise SystemExit(f"error: invalid JSON in {path}: {exc}") from None
    if not isinstance(data, (dict, list)):
        raise SystemExit(f"error: invalid JSON in {path}: unexpected type")
    return data


def _validate_consistency(manifest, state, exists):
    if not isinstance(manifest, list):
        raise SystemExit("error: invalid parts2-manifest.json: expected list")
    if not isinstance(state, dict):
        raise SystemExit("error: invalid forward-state.json: expected object")
    parts = {}
    missing = []
    for entry in manifest:
        if not isinstance(entry, dict):
            raise SystemExit(
                "error: invalid parts2-manifest.json: item is not an object"
            )
        sid = entry.get("sid")
        name = entry.get("name")
        if sid is None or not isinstance(name, str) or not name:
            raise SystemExit(
                "error: invalid parts2-manifest.json: item missing sid/name"
            )
        parts[f"{sid}:{name}"] = entry
        arcname = f"{PARTS_DIR}/{sid}/{name}"
        if not exists(arcname):
            missing.append(arcname)
    if missing:
        extra = f" (and {len(missing) - 5} more)" if len(missing) > 5 else ""
        raise SystemExit(
            f"error: {len(missing)} missing part file(s): "
            f"{', '.join(missing[:5])}{extra}"
        )
    orphan = []
    divergent = []
    for key, rec in state.items():
        if not isinstance(rec, dict) or rec.get("status") != "done":
            continue
        part = parts.get(key)
        if part is None:
            orphan.append(key)
        elif not part_matches(rec, part):
            divergent.append(key)
    if orphan:
        extra = f" (and {len(orphan) - 5} more)" if len(orphan) > 5 else ""
        raise SystemExit(
            f"error: done state without block in manifest: {len(orphan)}: "
            f"{', '.join(sorted(orphan)[:5])}{extra}"
        )
    if divergent:
        extra = f" (and {len(divergent) - 5} more)" if len(divergent) > 5 else ""
        raise SystemExit(
            f"error: done state divergent from manifest: {len(divergent)}: "
            f"{', '.join(sorted(divergent)[:5])}{extra}"
        )


def _check_source(source, include_raw):
    source = Path(source)
    for name in REQUIRED_FILES:
        if not (source / name).is_file():
            raise SystemExit(f"error: required file missing: {source / name}")
    if not (source / PARTS_DIR).is_dir():
        raise SystemExit(f"error: required directory missing: {source / PARTS_DIR}")
    files = list(REQUIRED_FILES)
    files.extend(name for name in OPTIONAL_FILES if (source / name).is_file())
    if include_raw and (source / RAW_FILE).is_file():
        files.append(RAW_FILE)
    state = _validate_json(source / "forward-state.json")
    manifest = _validate_json(source / "parts2-manifest.json")
    _validate_consistency(
        manifest,
        state,
        lambda name: (source / name).is_file(),
    )
    return files


def _archive_paths(source, files):
    return [(source / name, name) for name in files] + [(source / PARTS_DIR, PARTS_DIR)]


def _forbidden(name):
    base = name.rsplit("/", 1)[-1]
    return (
        base in ("bot.token", "env", ".env")
        or base.endswith(".env")
        or name.startswith("forward-logs")
        or name.startswith("tmp/")
        or name.startswith(".git/")
    )


def _verify_archive(path, files=None):
    try:
        with tarfile.open(path, "r:gz") as tar:
            members = {member.name: member for member in tar.getmembers()}
            names = list(members)
            parsed = {}
            for name in ("forward-state.json", "parts2-manifest.json"):
                member = members.get(name)
                if member is None or not member.isfile():
                    raise SystemExit(f"error: archive missing {name}")
                content = tar.extractfile(member)
                if content is None:
                    raise SystemExit(f"error: archive missing {name}")
                try:
                    parsed[name] = json.loads(content.read())
                except ValueError as exc:
                    raise SystemExit(f"error: invalid {name} in archive: {exc}")
            _validate_consistency(
                parsed["parts2-manifest.json"],
                parsed["forward-state.json"],
                lambda name: name in members and members[name].isfile(),
            )
    except (tarfile.TarError, OSError, EOFError, zlib.error) as exc:
        raise SystemExit(f"error: invalid archive: {exc}") from None
    if not any(name.startswith("parts2/") for name in names):
        raise SystemExit("error: archive missing parts2")
    bad = [name for name in names if _forbidden(name)]
    if bad:
        raise SystemExit(f"error: forbidden file in backup: {bad[:3]}")
    if files is not None and RAW_FILE not in names and RAW_FILE in files:
        raise SystemExit("error: full-raw missing in archive")


def _sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify(name=None, settings=None):
    settings = _normalize(settings or load_settings())
    dest = Path(settings["dir"])
    if name:
        archives = [dest / name]
        if not ARCHIVE_RE.match(name) or not archives[0].is_file():
            print(f"error: backup not found: {name}", file=sys.stderr)
            return 1
    else:
        archives = sorted(
            path
            for path in dest.glob(f"{PREFIX}*.tar.gz")
            if ARCHIVE_RE.match(path.name)
        )
        if not archives:
            print("no backups")
            return 0
    failed = 0
    for path in archives:
        try:
            sha_file = Path(str(path) + ".sha256")
            if not sha_file.is_file():
                raise SystemExit("missing .sha256 file")
            expected = sha_file.read_text(encoding="utf-8").split()[0]
            actual = _sha256_file(path)
            if expected != actual:
                raise SystemExit("sha256 mismatch")
            _verify_archive(path)
            print(f"ok: {path.name}")
        except (SystemExit, OSError, ValueError, IndexError) as exc:
            failed += 1
            print(f"error: {path.name}: {exc}", file=sys.stderr)
    return 0 if failed == 0 else 1


def _prune_old(dest, keep):
    archives = sorted(
        path
        for path in Path(dest).glob(f"{PREFIX}*.tar.gz")
        if ARCHIVE_RE.match(path.name)
    )
    removed = []
    for path in archives[:-keep] if len(archives) > keep else []:
        for candidate in (path, Path(str(path) + ".sha256")):
            try:
                candidate.unlink()
                removed.append(candidate.name)
            except OSError:
                pass
    return removed


@contextmanager
def _lock(dest):
    path = Path(dest) / LOCK_NAME
    try:
        fh = open(path, "a", encoding="utf-8")
    except OSError as exc:
        raise SystemExit(f"error: could not open lock: {exc}") from None
    try:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        fh.close()
        raise SystemExit("error: another backup is running") from None
    except OSError as exc:
        fh.close()
        if exc.errno in (errno.EAGAIN, errno.EWOULDBLOCK):
            raise SystemExit("error: another backup is running") from None
        raise SystemExit(f"error: backup lock: {exc}") from None
    try:
        yield
    finally:
        fcntl.flock(fh, fcntl.LOCK_UN)
        fh.close()


def _touch_private(path):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    os.close(fd)


def _create_backup(dest, source, files, keep, now=None):
    timestamp = int(now if now is not None else time.time())
    while True:
        stamp = datetime.fromtimestamp(timestamp).strftime("%Y%m%d-%H%M%S")
        name = f"{PREFIX}{stamp}.tar.gz"
        final = dest / name
        if not final.exists():
            break
        timestamp += 1
    tmp = dest / f".{name}.{os.getpid()}.tmp"
    sha_path = dest / (name + ".sha256")
    sha_tmp = dest / f".{name}.sha256.{os.getpid()}.tmp"
    meta = {
        "created_at": datetime.fromtimestamp(timestamp).isoformat(timespec="seconds"),
        "source": str(source),
        "version": VERSION,
        "files": files + [PARTS_DIR],
        "excluded": list(EXCLUDED),
    }
    meta_bytes = json.dumps(meta, indent=2, ensure_ascii=False).encode("utf-8")
    verified = False
    try:
        _touch_private(tmp)
        _touch_private(sha_tmp)
        with tarfile.open(tmp, "w:gz") as tar:
            info = tarfile.TarInfo(META_NAME)
            info.size = len(meta_bytes)
            info.mode = 0o600
            info.mtime = timestamp
            tar.addfile(info, io.BytesIO(meta_bytes))
            for path, arcname in _archive_paths(source, files):
                tar.add(path, arcname=arcname)
        os.chmod(tmp, 0o600)
        with open(tmp, "rb") as f:
            os.fsync(f.fileno())
        os.replace(tmp, final)
        digest = _sha256_file(final)
        sha_tmp.write_text(f"{digest}  {name}\n", encoding="utf-8")
        os.chmod(sha_tmp, 0o600)
        os.replace(sha_tmp, sha_path)
        _verify_archive(final, files)
        verified = True
    except BaseException:
        for path in (tmp, sha_tmp):
            try:
                path.unlink()
            except OSError:
                pass
        if not verified:
            for path in (final, sha_path):
                try:
                    path.unlink()
                except OSError:
                    pass
        raise
    removed = _prune_old(dest, keep)
    return final, digest, removed


def run(settings=None, dry_run=False, source=None, scheduled=False, now=None):
    settings = _normalize(settings or load_settings())
    if scheduled and not settings["enabled"]:
        print("automatic backup disabled")
        return 0
    source = Path(source or paths.BASE).resolve()
    files = _check_source(source, settings["include_raw"])
    dest = Path(settings["dir"]).resolve()
    if dest == source or source in dest.parents:
        raise SystemExit("error: destination cannot be inside source")
    if dry_run:
        print(f"destination: {dest}")
        print(f"keep: {settings['keep']} backups")
        print("files:")
        for path, arcname in _archive_paths(source, files):
            print(f"  {arcname}")
        print("excluded: secrets/config, logs, tmp, .git")
        return 0

    if dest.exists():
        if not dest.is_dir():
            print(f"error: destination is not a directory: {dest}", file=sys.stderr)
            return 1
    else:
        try:
            dest.mkdir(parents=True, exist_ok=True)
            os.chmod(dest, 0o700)
        except OSError as exc:
            print(f"error: invalid destination: {exc}", file=sys.stderr)
            return 1
    try:
        with _lock(dest):
            final, digest, removed = _create_backup(
                dest, source, files, settings["keep"], now=now
            )
    except SystemExit:
        raise
    except Exception as exc:
        print(f"error: backup failed: {exc}", file=sys.stderr)
        return 1
    print(f"backup: {final}")
    print(f"sha256: {digest}")
    print(f"size: {final.stat().st_size / 1024**2:.1f} MiB")
    if removed:
        print("removed: " + ", ".join(removed))
    return 0


def list_backups(settings=None):
    settings = _normalize(settings or load_settings())
    dest = Path(settings["dir"])
    if not dest.is_dir():
        return []
    items = []
    for path in sorted(dest.glob(f"{PREFIX}*.tar.gz"), reverse=True):
        if not ARCHIVE_RE.match(path.name):
            continue
        try:
            stat = path.stat()
        except OSError:
            continue
        items.append(
            {
                "name": path.name,
                "path": str(path),
                "size": stat.st_size,
                "mtime": stat.st_mtime,
                "sha": Path(str(path) + ".sha256").is_file(),
            }
        )
    return items


def _run(args, timeout=30):
    try:
        result = subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=systemd_units.locale_env(),
        )
    except Exception as exc:
        return False, str(exc)
    return result.returncode == 0, (result.stdout or result.stderr).strip()


def _systemctl(*args, timeout=30):
    return _run(["systemctl", "--user", *args], timeout=timeout)


def timer_state():
    ok, detail = _systemctl("is-active", "clonegram-backup.timer", timeout=2)
    return detail or ("active" if ok else "inactive")


def _say(message, quiet=False, err=False):
    if not quiet:
        print(message, file=sys.stderr if err else sys.stdout)


def status():
    settings = load_settings()
    items = list_backups(settings)
    last = items[0] if items else None
    print(f"dir:        {settings['dir']}")
    print(f"automatic:  {'yes' if settings['enabled'] else 'no'}")
    print(f"retention:  {settings['keep']} backups")
    print(f"full-raw:   {'yes' if settings['include_raw'] else 'no'}")
    print(f"timer:      {timer_state()}")
    if last:
        stamp = datetime.fromtimestamp(last["mtime"]).strftime("%Y-%m-%d %H:%M")
        print(f"last:       {last['name']} ({last['size'] / 1024**2:.1f} MiB, {stamp})")
    else:
        print("last:       none")
    print(f"backups:    {len(items)}")
    return 0


def _unit_text(path):
    return systemd_units.render_unit_text(path, REPO, paths.BASE)


def install_timer(quiet=False):
    try:
        systemd_units.write_units(
            UNIT_DIR,
            (
                ("clonegram-backup.service", SERVICE_TEMPLATE, None),
                ("clonegram-backup.timer", TIMER_TEMPLATE, None),
            ),
            REPO,
            paths.BASE,
        )
    except (OSError, ValueError) as exc:
        _say(f"error: install unit: {exc}", quiet, err=True)
        return 1
    ok, detail = systemd_units.enable_timer(_systemctl, "clonegram-backup.timer")
    if not ok:
        _say(f"error: {detail}", quiet, err=True)
        return 1
    _say("backup timer installed and enabled", quiet)
    return 0


def uninstall_timer(quiet=False):
    errors = systemd_units.remove_units(
        _systemctl,
        UNIT_DIR,
        ("clonegram-backup.service", "clonegram-backup.timer"),
        "clonegram-backup.timer",
    )
    if errors:
        for error in errors:
            _say(f"error: {error}", quiet, err=True)
        return 1
    _say("backup timer removed", quiet)
    return 0


def apply_timer(settings=None, quiet=False):
    settings = _normalize(settings or load_settings())
    if settings["enabled"]:
        return install_timer(quiet=quiet)
    return uninstall_timer(quiet=quiet)


def save_with_timer(values, quiet=False):
    previous = load_settings()
    settings = save_settings(values)
    try:
        if quiet:
            rc = apply_timer(settings, quiet=True)
        else:
            rc = apply_timer(settings)
    except Exception:
        rc = 1
    if rc != 0:
        rollback = dict(previous)
        if not settings["enabled"]:
            rollback["enabled"] = False
        try:
            save_settings(rollback)
        except OSError:
            pass
        return rollback, rc
    return settings, rc


def setup(dir=None, enabled=None, keep=None, include_raw=None, assume_yes=False):
    current = load_settings()
    interactive = sys.stdin.isatty() and not assume_yes
    if dir is None:
        if interactive:
            raw = input(f"Backup destination [{current['dir']}]: ").strip()
            dir = raw or current["dir"]
        else:
            dir = current["dir"]
    if enabled is None:
        if interactive:
            default = "Y" if current["enabled"] else "N"
            raw = input(f"Enable automatic backup? [{default}] ").strip().lower()
            if raw in ("y", "yes"):
                enabled = True
            elif raw in ("n", "no"):
                enabled = False
            else:
                enabled = current["enabled"]
        else:
            enabled = current["enabled"]
    if keep is None:
        if interactive:
            raw = input(f"How many backups to keep? [{current['keep']}]: ").strip()
            keep = _int(raw, current["keep"]) if raw else current["keep"]
        else:
            keep = current["keep"]
    if include_raw is None:
        if interactive:
            default = "Y" if current["include_raw"] else "n"
            raw = input(f"Include full-raw.json? [{default}] ").strip().lower()
            if raw in ("y", "yes"):
                include_raw = True
            elif raw in ("n", "no"):
                include_raw = False
            else:
                include_raw = current["include_raw"]
        else:
            include_raw = current["include_raw"]
    settings, rc = save_with_timer(
        {
            "dir": dir,
            "enabled": enabled,
            "keep": keep,
            "include_raw": include_raw,
        }
    )
    print(
        f"backup: dir={settings['dir']} automatic="
        f"{'yes' if settings['enabled'] else 'no'} "
        f"keep={settings['keep']} full-raw="
        f"{'yes' if settings['include_raw'] else 'no'}"
    )
    return rc


def set_enabled(value):
    _, rc = save_with_timer({"enabled": bool(value)})
    if rc != 0:
        return rc
    print(f"automatic backup: {'enabled' if value else 'disabled'}")
    return 0
