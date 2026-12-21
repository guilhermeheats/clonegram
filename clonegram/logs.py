import os
import shutil
import subprocess
import sys
import time

from . import paths, systemd_units
from .lock import FileLock

DEFAULT_DAYS = 3
DEFAULT_RUN_LOG_MAX_BYTES = 5 << 20
DEFAULT_RUN_LOG_KEEP = 3
HOME = os.path.expanduser("~")
UNIT_DIR = os.path.join(HOME, ".config/systemd/user")
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SERVICE_TEMPLATE = os.path.join(REPO, "scripts", "clonegram-prune.service")
TIMER_TEMPLATE = os.path.join(REPO, "scripts", "clonegram-prune.timer")


def _log_entries():
    try:
        entries = list(os.scandir(paths.LOG_DIR))
    except OSError:
        return []
    files = []
    for entry in entries:
        if not entry.name.endswith(".log"):
            continue
        try:
            if not entry.is_file():
                continue
            stat = entry.stat()
        except OSError:
            continue
        files.append((entry.path, stat.st_mtime, stat.st_size))
    return files


def rotate_run_log(path=None, max_bytes=None, keep=None):
    """Rotaciona forward-run.log com copytruncate preservando o fd do systemd."""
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
        for index in range(keep - 1, 0, -1):
            source = f"{path}.{index}"
            if os.path.exists(source):
                os.replace(source, f"{path}.{index + 1}")
        with open(path, "rb") as source, open(tmp, "wb") as target:
            shutil.copyfileobj(source, target, 1 << 20)
            target.flush()
            os.fsync(target.fileno())
        os.chmod(tmp, stat.st_mode & 0o777)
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


def _prune(days, assume_yes, dry_run):
    files = _log_entries()
    if not files:
        print("nada a remover")
        return 0
    latest = max(files, key=lambda item: item[1])[0]
    cutoff = time.time() - days * 86400
    targets = [
        (path, size) for path, mtime, size in files if mtime < cutoff and path != latest
    ]
    if not targets:
        print("nada a remover")
        return 0
    total = sum(size for _, size in targets)
    print(f"logs com mais de {days} dia(s): {len(targets)} ({total / 1024**2:.1f} MiB)")
    for path, _ in targets[:10]:
        print(f"  {os.path.basename(path)}")
    if len(targets) > 10:
        print(f"  ... e mais {len(targets) - 10}")
    if dry_run:
        return 0
    if not assume_yes:
        try:
            answer = input(f"remover {len(targets)} log(s)? [s/N] ")
        except EOFError:
            print("use -y para confirmar sem TTY", file=sys.stderr)
            return 2
        if answer.strip().lower() not in ("s", "sim", "y", "yes"):
            print("cancelado")
            return 0
    removed = 0
    freed = 0
    for path, size in targets:
        try:
            os.remove(path)
            removed += 1
            freed += size
        except OSError as exc:
            print(f"erro: {path}: {exc}", file=sys.stderr)
    print(f"removidos={removed} liberado={freed / 1024**2:.1f} MiB")
    return 0 if removed == len(targets) else 1


def prune(days=DEFAULT_DAYS, assume_yes=False, dry_run=False):
    if days < 1:
        print("erro: --days deve ser >= 1", file=sys.stderr)
        return 2
    if dry_run:
        return _prune(days, assume_yes, dry_run=True)
    lock_path = paths.LOG_DIR.rstrip(os.sep) + ".lock"
    lock = FileLock(lock_path)
    if not lock.acquire():
        if lock.busy:
            print("erro: outro prune-logs em execução", file=sys.stderr)
        else:
            print(f"erro: lock do prune-logs: {lock.error}", file=sys.stderr)
        return 1
    try:
        return _prune(days, assume_yes, dry_run=False)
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
        _say("erro: --days deve ser >= 1", quiet, err=True)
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
        _say(f"erro: instalar unit: {exc}", quiet, err=True)
        return 1
    ok, detail = systemd_units.enable_timer(_systemctl, "clonegram-prune.timer")
    if not ok:
        _say(f"erro: {detail}", quiet, err=True)
        return 1
    _say(f"timer de prune instalado (--days {days})", quiet)
    return 0


def uninstall_timer(quiet=False):
    names = ("clonegram-prune.service", "clonegram-prune.timer")
    unit_paths = [os.path.join(UNIT_DIR, name) for name in names]
    if not any(os.path.exists(path) for path in unit_paths):
        _say("timer de prune já ausente", quiet)
        return 0
    errors = systemd_units.remove_units(
        _systemctl,
        UNIT_DIR,
        names,
        "clonegram-prune.timer",
    )
    if errors:
        for error in errors:
            _say(f"erro: {error}", quiet, err=True)
        return 1
    _say("timer de prune removido", quiet)
    return 0
