import os
import sys
import time

from . import paths

DEFAULT_DAYS = 3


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
