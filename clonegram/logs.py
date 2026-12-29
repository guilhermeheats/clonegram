import gzip
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass

from . import atomic, config, paths, service, sizes, systemd_units
from .lock import FileLock

DEFAULT_DAYS = 3
DEFAULT_COMPRESS_AFTER_DAYS = 1
DEFAULT_MAX_BYTES = 512 << 20
ENV_COMPRESS_AFTER_DAYS = "CLONEGRAM_LOGS_COMPRESS_AFTER_DAYS"
ENV_MAX_BYTES = "CLONEGRAM_LOGS_MAX_BYTES"
ACTIVE_GRACE_SECONDS = 15 * 60
STALE_TEMP_AGE = 4 * 3600
DEFAULT_RUN_LOG_MAX_BYTES = 5 << 20
DEFAULT_RUN_LOG_KEEP = 3
HOME = os.path.expanduser("~")
UNIT_DIR = os.path.join(HOME, ".config/systemd/user")
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SERVICE_TEMPLATE = systemd_units.template("clonegram-prune.service")
TIMER_TEMPLATE = systemd_units.template("clonegram-prune.timer")


@dataclass(frozen=True)
class _LogEntry:
    path: str
    mtime: float
    size: int
    mode: int
    compressed: bool
    identity: tuple


def parse_size(value):
    if isinstance(value, bool):
        raise ValueError(f"invalid size: {value!r}")
    if isinstance(value, int):
        if value < 0:
            raise ValueError(f"invalid size: {value!r}")
        return value
    if not isinstance(value, str):
        raise ValueError(f"invalid size: {value!r}")
    return sizes.parse_size(value, allow_zero=True)


def _env_int(name, default):
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = int(raw)
    except ValueError:
        print(
            f"warning: {name}={raw!r} is not an integer; using default {default}",
            file=sys.stderr,
        )
        return default
    if value < 1:
        print(
            f"warning: {name}={raw!r} must be >= 1; using default {default}",
            file=sys.stderr,
        )
        return default
    return value


def _env_size(name, default):
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        return parse_size(raw)
    except ValueError as exc:
        print(
            f"warning: {name}={raw!r}: {exc}; using default {default}",
            file=sys.stderr,
        )
        return default


def _log_entries():
    try:
        entries = list(os.scandir(paths.LOG_DIR))
    except OSError:
        return []
    files = []
    for entry in entries:
        name = entry.name
        if not (name.endswith(".log") or name.endswith(".log.gz")):
            continue
        try:
            if not entry.is_file(follow_symlinks=False):
                continue
            info = entry.stat(follow_symlinks=False)
            if not stat.S_ISREG(info.st_mode):
                continue
        except OSError:
            continue
        files.append(
            _LogEntry(
                path=entry.path,
                mtime=info.st_mtime,
                size=info.st_size,
                mode=stat.S_IMODE(info.st_mode),
                compressed=name.endswith(".log.gz"),
                identity=(
                    info.st_dev,
                    info.st_ino,
                    info.st_size,
                    info.st_mtime_ns,
                ),
            )
        )
    return files


def _active_block_names():
    names = set()
    try:
        worker = service.pid()
        if not worker:
            return names
        for pid in service.worker_tdl_pids(worker):
            match = re.search(
                r"parts2/(\d+)/(\d+)\.json",
                " ".join(service._cmdline(pid)),
            )
            if match:
                names.add(f"{int(match.group(1))}-{int(match.group(2))}.log")
    except OSError:
        pass
    return names


def _active_grace_seconds():
    return max(ACTIVE_GRACE_SECONDS, config.part_timeout())


def _cleanup_stale_temps(now):
    try:
        entries = list(os.scandir(paths.LOG_DIR))
    except OSError:
        return
    cutoff = now - STALE_TEMP_AGE
    for entry in entries:
        name = entry.name
        if not (name.startswith(".") and ".log.gz." in name and name.endswith(".tmp")):
            continue
        try:
            if not entry.is_file(follow_symlinks=False):
                continue
            info = entry.stat(follow_symlinks=False)
            if not stat.S_ISREG(info.st_mode) or info.st_mtime >= cutoff:
                continue
            current = os.lstat(entry.path)
            if (current.st_dev, current.st_ino) != (info.st_dev, info.st_ino):
                continue
            os.unlink(entry.path)
        except OSError:
            continue


def _protected_paths(entries, now):
    protected = set()
    if entries:
        protected.add(max(entries, key=lambda item: (item.mtime, item.path)).path)
        plain = [entry for entry in entries if not entry.compressed]
        if plain:
            protected.add(max(plain, key=lambda item: (item.mtime, item.path)).path)
            grace = _active_grace_seconds()
            for entry in plain:
                if entry.mtime >= now - grace:
                    protected.add(entry.path)
    active = _active_block_names()
    for entry in entries:
        base = os.path.basename(entry.path)
        original = base[:-3] if base.endswith(".gz") else base
        if base in active or original in active:
            protected.add(entry.path)
    return protected


class _CountingWriter:
    def __init__(self):
        self.size = 0

    def write(self, data):
        self.size += len(data)
        return len(data)

    def flush(self):
        pass


def _open_source(entry):
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(entry.path, flags)
    except OSError as exc:
        raise OSError(f"open {entry.path}: {exc}") from exc
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise OSError(f"not a regular file: {entry.path}")
        if (
            info.st_dev,
            info.st_ino,
            info.st_size,
            info.st_mtime_ns,
        ) != entry.identity:
            raise OSError("log changed during prune")
        return fd, info
    except BaseException:
        os.close(fd)
        raise


def _estimate_compressed_size(entry):
    sink = _CountingWriter()
    try:
        fd, _info = _open_source(entry)
        try:
            source = os.fdopen(fd, "rb")
        except BaseException:
            os.close(fd)
            raise
        with source:
            with gzip.GzipFile(
                filename="",
                mode="wb",
                fileobj=sink,
                compresslevel=6,
                mtime=int(entry.mtime),
            ) as archive:
                shutil.copyfileobj(source, archive, 1 << 20)
        return sink.size
    except OSError:
        return max(0, entry.size // 4)


def _has_newer_gzip(entry):
    try:
        existing = os.lstat(entry.path + ".gz")
    except OSError:
        return False
    return stat.S_ISREG(existing.st_mode) and existing.st_mtime >= entry.mtime


def _same_identity(info, identity):
    return (
        info.st_dev,
        info.st_ino,
        info.st_size,
        info.st_mtime_ns,
    ) == identity


def _compress_entry(entry):
    target = entry.path + ".gz"
    try:
        existing = os.lstat(target)
    except FileNotFoundError:
        existing = None
    except OSError as exc:
        raise OSError(f"stat {target}: {exc}") from exc
    source_fd, info = _open_source(entry)
    if existing is not None:
        if not stat.S_ISREG(existing.st_mode):
            os.close(source_fd)
            raise OSError("target is not a regular file")
        if existing.st_mtime >= info.st_mtime:
            os.close(source_fd)
            return None
    try:
        source = os.fdopen(source_fd, "rb")
    except BaseException:
        os.close(source_fd)
        raise
    mode = stat.S_IMODE(info.st_mode)
    parent = os.path.dirname(os.path.abspath(target))
    try:
        tmp_fd, tmp = tempfile.mkstemp(
            prefix=f".{os.path.basename(target)}.",
            suffix=".tmp",
            dir=parent,
        )
    except BaseException:
        source.close()
        raise
    tmp_identity = None
    try:
        try:
            os.fchmod(tmp_fd, mode)
            tmp_stat = os.fstat(tmp_fd)
            tmp_identity = (tmp_stat.st_dev, tmp_stat.st_ino)
            raw = os.fdopen(tmp_fd, "wb")
        except BaseException:
            os.close(tmp_fd)
            raise
        tmp_fd = None
        with source, raw:
            with gzip.GzipFile(
                filename="",
                mode="wb",
                fileobj=raw,
                compresslevel=6,
                mtime=int(info.st_mtime),
            ) as archive:
                shutil.copyfileobj(source, archive, 1 << 20)
            raw.flush()
            os.fsync(raw.fileno())
        os.utime(tmp, (info.st_atime, info.st_mtime))
        current_tmp = os.lstat(tmp)
        if (
            not stat.S_ISREG(current_tmp.st_mode)
            or (current_tmp.st_dev, current_tmp.st_ino) != tmp_identity
        ):
            raise OSError("temporary file changed during compression")
        latest = os.lstat(entry.path)
        if not _same_identity(latest, entry.identity):
            raise OSError("log changed during compression")
        os.replace(tmp, target)
        tmp = None
        atomic._fsync_dir(parent)
        latest = os.lstat(entry.path)
        if not _same_identity(latest, entry.identity):
            raise OSError("log changed during compression")
        os.unlink(entry.path)
        return os.path.getsize(target)
    except BaseException:
        try:
            source.close()
        except OSError:
            pass
        if tmp_fd is not None:
            try:
                os.close(tmp_fd)
            except OSError:
                pass
        if tmp is not None:
            try:
                os.unlink(tmp)
            except OSError:
                pass
        raise


def _plan_prune(entries, now, days, compress_after_days, max_bytes):
    protected = _protected_paths(entries, now)
    cutoff = now - days * 86400
    compress_cutoff = now - compress_after_days * 86400
    by_path = {entry.path: entry for entry in entries}
    removals = []
    kept = []
    for entry in entries:
        if entry.path in protected:
            kept.append(entry)
        elif entry.mtime < cutoff:
            removals.append(entry)
        else:
            kept.append(entry)
    compressions = []
    compress_by_path = {}
    replaced = {}

    def add_compression(entry):
        if entry.path in compress_by_path:
            return True
        target_path = entry.path + ".gz"
        target = by_path.get(target_path)
        if target is not None:
            if target.path in protected:
                return False
            if target.mtime >= entry.mtime:
                return False
        if _has_newer_gzip(entry):
            return False
        if target is not None:
            removals[:] = [item for item in removals if item.path != target_path]
            replaced[entry.path] = target
        compress_by_path[entry.path] = entry
        compressions.append(entry)
        return True

    for entry in kept:
        if entry.compressed or entry.path in protected:
            continue
        if entry.mtime < compress_cutoff:
            add_compression(entry)
    replaced_paths = {target.path for target in replaced.values()}
    kept = [entry for entry in kept if entry.path not in replaced_paths]
    items = []
    for entry in kept:
        if entry.path in compress_by_path:
            items.append(
                {
                    "entry": entry,
                    "path": entry.path + ".gz",
                    "mtime": entry.mtime,
                    "size": _estimate_compressed_size(entry),
                    "protected": entry.path in protected,
                    "compress": True,
                }
            )
        else:
            items.append(
                {
                    "entry": entry,
                    "path": entry.path,
                    "mtime": entry.mtime,
                    "size": entry.size,
                    "protected": entry.path in protected,
                    "compress": False,
                }
            )
    total = sum(item["size"] for item in items)
    if max_bytes > 0 and total > max_bytes:
        candidates = sorted(
            (
                item
                for item in items
                if not item["entry"].compressed
                and not item["protected"]
                and not item["compress"]
                and not _has_newer_gzip(item["entry"])
            ),
            key=lambda item: (item["mtime"], item["path"]),
        )
        for item in candidates:
            if total <= max_bytes:
                break
            entry = item["entry"]
            target_path = entry.path + ".gz"
            target_item = next(
                (candidate for candidate in items if candidate["path"] == target_path),
                None,
            )
            if target_item is not None and target_item["protected"]:
                continue
            if not add_compression(entry):
                continue
            if target_item is not None:
                items.remove(target_item)
                total -= target_item["size"]
            old_size = item["size"]
            new_size = _estimate_compressed_size(entry)
            item["path"] = entry.path + ".gz"
            item["size"] = new_size
            item["compress"] = True
            total += new_size - old_size
    if max_bytes > 0 and total > max_bytes:
        removable = sorted(
            (item for item in items if not item["protected"]),
            key=lambda item: (item["mtime"], item["path"]),
        )
        for item in removable:
            if total <= max_bytes:
                break
            entry = item["entry"]
            if item["compress"]:
                compressions = [
                    candidate
                    for candidate in compressions
                    if candidate.path != entry.path
                ]
                compress_by_path.pop(entry.path, None)
                target = replaced.pop(entry.path, None)
                if target is not None:
                    removals.append(target)
            removals.append(entry)
            total -= item["size"]
            items.remove(item)
    limit_exceeded = max_bytes > 0 and total > max_bytes
    return compressions, removals, limit_exceeded


def rotate_run_log(path=None, max_bytes=None, keep=None):
    """Rotates forward-run.log with copytruncate preserving the systemd fd."""
    path = path or paths.LOG
    max_bytes = DEFAULT_RUN_LOG_MAX_BYTES if max_bytes is None else max_bytes
    keep = DEFAULT_RUN_LOG_KEEP if keep is None else keep
    if max_bytes <= 0 or keep < 1:
        return False
    try:
        stat = os.stat(path)
    except OSError:
        return False
    if stat.st_size < max_bytes:
        return False
    tmp = f"{path}.1.tmp"
    try:
        with open(path, "rb") as source, open(tmp, "wb") as target:
            shutil.copyfileobj(source, target, 1 << 20)
            target.flush()
            os.fsync(target.fileno())
        os.chmod(tmp, stat.st_mode & 0o777)
        for index in range(keep - 1, 0, -1):
            source = f"{path}.{index}"
            if os.path.exists(source):
                os.replace(source, f"{path}.{index + 1}")
        os.replace(tmp, f"{path}.1")
        with open(path, "r+b") as handle:
            handle.truncate(0)
            handle.flush()
            os.fsync(handle.fileno())
    except OSError:
        try:
            os.remove(tmp)
        except OSError:
            pass
        return False
    return True


def _print_action_list(label, entries, detail=""):
    suffix = f" {detail}" if detail else ""
    print(f"{label} {len(entries)}{suffix}")
    for entry in entries[:10]:
        print(f"  {os.path.basename(entry.path)}")
    if len(entries) > 10:
        print(f"  ... and {len(entries) - 10} more")


def _prune(days, assume_yes, dry_run, compress_after_days, max_bytes):
    now = time.time()
    if not dry_run:
        _cleanup_stale_temps(now)
    files = _log_entries()
    if not files:
        print("nothing to remove")
        return 0
    compressions, removals, limit_exceeded = _plan_prune(
        files,
        now,
        days,
        compress_after_days,
        max_bytes,
    )
    if limit_exceeded:
        print(
            f"warning: protected block logs exceed --max-bytes ({max_bytes})",
            file=sys.stderr,
        )
    if not compressions and not removals:
        print("nothing to remove")
        return 0
    if compressions:
        estimated = sum(_estimate_compressed_size(entry) for entry in compressions)
        label = "would compress:" if dry_run else "compress:"
        _print_action_list(
            label,
            compressions,
            f"({estimated / 1024**2:.1f} MiB after)",
        )
    if removals:
        total_remove = sum(entry.size for entry in removals)
        label = "would remove:" if dry_run else "remove:"
        _print_action_list(
            label,
            removals,
            f"({total_remove / 1024**2:.1f} MiB)",
        )
    if dry_run:
        return 0
    if not assume_yes:
        parts = []
        if compressions:
            parts.append(f"compress {len(compressions)}")
        if removals:
            parts.append(f"remove {len(removals)}")
        try:
            answer = input(f"{' and '.join(parts)} log(s)? [y/N] ")
        except EOFError:
            print("use -y to confirm without a TTY", file=sys.stderr)
            return 2
        if answer.strip().lower() not in ("y", "yes"):
            print("canceled")
            return 0
    errors = False
    compressed = 0
    saved = 0
    for entry in compressions:
        try:
            new_size = _compress_entry(entry)
            if new_size is None:
                continue
            compressed += 1
            saved += max(0, entry.size - new_size)
        except OSError as exc:
            print(f"error: {entry.path}: {exc}", file=sys.stderr)
            errors = True
    removed = 0
    freed = 0
    for entry in removals:
        try:
            current = os.lstat(entry.path)
            if not stat.S_ISREG(current.st_mode):
                raise OSError("not a regular file")
            if (
                current.st_dev,
                current.st_ino,
                current.st_size,
                current.st_mtime_ns,
            ) != entry.identity:
                raise OSError("log changed during prune")
            os.unlink(entry.path)
            removed += 1
            freed += entry.size
        except OSError as exc:
            print(f"error: {entry.path}: {exc}", file=sys.stderr)
            errors = True
    if compressions:
        print(f"compressed={compressed} saved={saved / 1024**2:.1f} MiB")
    print(f"removed={removed} freed={freed / 1024**2:.1f} MiB")
    return 0 if not errors else 1


def prune(
    days=DEFAULT_DAYS,
    assume_yes=False,
    dry_run=False,
    compress_after_days=None,
    max_bytes=None,
):
    if days < 1:
        print("error: --days must be >= 1", file=sys.stderr)
        return 2
    if compress_after_days is None:
        compress_after_days = _env_int(
            ENV_COMPRESS_AFTER_DAYS,
            DEFAULT_COMPRESS_AFTER_DAYS,
        )
    elif isinstance(compress_after_days, bool):
        print("error: --compress-after-days must be >= 1", file=sys.stderr)
        return 2
    else:
        try:
            compress_after_days = int(compress_after_days)
        except (TypeError, ValueError):
            print("error: --compress-after-days must be >= 1", file=sys.stderr)
            return 2
        if compress_after_days < 1:
            print("error: --compress-after-days must be >= 1", file=sys.stderr)
            return 2
    if max_bytes is None:
        max_bytes = _env_size(ENV_MAX_BYTES, DEFAULT_MAX_BYTES)
    else:
        try:
            max_bytes = parse_size(max_bytes)
        except ValueError as exc:
            print(f"error: --max-bytes: {exc}", file=sys.stderr)
            return 2
    if dry_run:
        return _prune(
            days,
            assume_yes,
            dry_run=True,
            compress_after_days=compress_after_days,
            max_bytes=max_bytes,
        )
    lock_path = paths.LOG_DIR.rstrip(os.sep) + ".lock"
    lock = FileLock(lock_path)
    if not lock.acquire():
        if lock.busy:
            print("error: another prune-logs is running", file=sys.stderr)
        else:
            print(f"error: prune-logs lock: {lock.error}", file=sys.stderr)
        return 1
    try:
        return _prune(
            days,
            assume_yes,
            dry_run=False,
            compress_after_days=compress_after_days,
            max_bytes=max_bytes,
        )
    finally:
        lock.release()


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


def _say(message, quiet=False, err=False):
    if not quiet:
        print(message, file=sys.stderr if err else sys.stdout)


def _unit_text(path, days=DEFAULT_DAYS):
    return systemd_units.render_unit_text(path, REPO, paths.BASE, days=days)


def install_timer(days=DEFAULT_DAYS, quiet=False):
    if days < 1:
        _say("error: --days must be >= 1", quiet, err=True)
        return 2
    try:
        systemd_units.write_units(
            UNIT_DIR,
            (
                ("clonegram-prune.service", SERVICE_TEMPLATE, days),
                ("clonegram-prune.timer", TIMER_TEMPLATE, None),
            ),
            REPO,
            paths.BASE,
        )
    except (OSError, ValueError) as exc:
        _say(f"error: install unit: {exc}", quiet, err=True)
        return 1
    ok, detail = systemd_units.enable_timer(_systemctl, "clonegram-prune.timer")
    if not ok:
        _say(f"error: {detail}", quiet, err=True)
        return 1
    _say(f"prune timer installed (--days {days})", quiet)
    return 0


def uninstall_timer(quiet=False):
    names = ("clonegram-prune.service", "clonegram-prune.timer")
    unit_paths = [os.path.join(UNIT_DIR, name) for name in names]
    if not any(os.path.exists(path) for path in unit_paths):
        _say("prune timer already absent", quiet)
        return 0
    errors = systemd_units.remove_units(
        _systemctl,
        UNIT_DIR,
        names,
        "clonegram-prune.timer",
    )
    if errors:
        for error in errors:
            _say(f"error: {error}", quiet, err=True)
        return 1
    _say("prune timer removed", quiet)
    return 0
