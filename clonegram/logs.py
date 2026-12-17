import os
import subprocess
import sys
import time
from pathlib import Path

from . import paths

DEFAULT_DAYS = 3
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


def prune(days=DEFAULT_DAYS, assume_yes=False, dry_run=False):
    if days < 1:
        print("erro: --days deve ser >= 1", file=sys.stderr)
        return 2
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


def _run(args, timeout=30):
    try:
        result = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    except Exception as exc:
        return False, str(exc)
    return result.returncode == 0, (result.stdout or result.stderr).strip()


def _systemctl(*args, timeout=30):
    return _run(["systemctl", "--user", *args], timeout=timeout)


def _say(message, quiet=False, err=False):
    if not quiet:
        print(message, file=sys.stderr if err else sys.stdout)


def _unit_text(path, days=DEFAULT_DAYS):
    text = Path(path).read_text(encoding="utf-8")
    text = text.replace(
        "WorkingDirectory=%h/Projects/clonegram", f"WorkingDirectory={REPO}"
    )
    text = text.replace(
        "Environment=CLONEGRAM_DIR=%h/Projects/clonegram",
        f"Environment=CLONEGRAM_DIR={paths.BASE}",
    )
    text = text.replace("/usr/bin/python3", sys.executable)
    if days is not None:
        if "{{DAYS}}" not in text:
            raise ValueError("template sem {{DAYS}}")
        text = text.replace("{{DAYS}}", str(days))
    return text


def install_timer(days=DEFAULT_DAYS, quiet=False):
    if days < 1:
        _say("erro: --days deve ser >= 1", quiet, err=True)
        return 2
    try:
        os.makedirs(UNIT_DIR, exist_ok=True)
        for name, template in (
            ("clonegram-prune.service", SERVICE_TEMPLATE),
            ("clonegram-prune.timer", TIMER_TEMPLATE),
        ):
            template_days = days if name.endswith(".service") else None
            Path(os.path.join(UNIT_DIR, name)).write_text(
                _unit_text(template, days=template_days), encoding="utf-8"
            )
    except (OSError, ValueError) as exc:
        _say(f"erro: instalar unit: {exc}", quiet, err=True)
        return 1
    ok, detail = _systemctl("daemon-reload")
    if not ok:
        _say(f"erro: daemon-reload: {detail}", quiet, err=True)
        return 1
    ok, detail = _systemctl("enable", "--now", "clonegram-prune.timer")
    if not ok:
        _say(f"erro: enable timer: {detail}", quiet, err=True)
        return 1
    _say(f"timer de prune instalado (--days {days})", quiet)
    return 0


def uninstall_timer(quiet=False):
    names = ("clonegram-prune.service", "clonegram-prune.timer")
    paths = [os.path.join(UNIT_DIR, name) for name in names]
    if not any(os.path.exists(path) for path in paths):
        _say("timer de prune já ausente", quiet)
        return 0
    errors = []
    ok, detail = _systemctl("disable", "--now", "clonegram-prune.timer")
    if not ok:
        low = (detail or "").lower()
        missing = ("not loaded", "does not exist", "no such file", "not found")
        if not any(marker in low for marker in missing):
            errors.append(f"disable timer: {detail}")
    for name, path in zip(names, paths):
        try:
            os.remove(path)
        except FileNotFoundError:
            pass
        except OSError as exc:
            errors.append(f"remover {name}: {exc}")
    ok, detail = _systemctl("daemon-reload")
    if not ok:
        errors.append(f"daemon-reload: {detail}")
    if errors:
        for error in errors:
            _say(f"erro: {error}", quiet, err=True)
        return 1
    _say("timer de prune removido", quiet)
    return 0
