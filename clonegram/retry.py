import os
import sys

from . import paths, service
from .state import load as load_state
from .state import save as save_state
from .telegram.tdl import auth_error_line

TAIL_BYTES = 64 * 1024


def _tail_text(path, limit=TAIL_BYTES):
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - limit))
            return f.read().decode("utf-8", "replace")
    except OSError:
        return ""


def auth_failed_keys(state):
    keys = []
    for key, rec in state.items():
        if rec.get("status") != "failed":
            continue
        sid = rec.get("sid")
        part = rec.get("part")
        if sid is None or part is None:
            continue
        log_path = os.path.join(paths.LOG_DIR, f"{sid}-{part}.log")
        if auth_error_line(_tail_text(log_path)):
            keys.append(key)
    return sorted(keys)


def _print_keys(keys):
    print(f"falhas por auth: {len(keys)}")
    for key in keys[:20]:
        print(f"  {key}")
    if len(keys) > 20:
        print(f"  ... e mais {len(keys) - 20}")


def run(assume_yes=False, dry_run=False):
    state = load_state(paths.STATE)
    keys = auth_failed_keys(state)
    if not keys:
        print("nada a resetar")
        return 0

    _print_keys(keys)
    if dry_run:
        return 0

    if not assume_yes:
        try:
            answer = input(f"resetar tentativas de {len(keys)} parte(s)? [s/N] ")
        except EOFError:
            print("use -y para confirmar sem TTY", file=sys.stderr)
            return 2
        if answer.strip().lower() not in ("s", "sim", "y", "yes"):
            print("cancelado")
            return 0

    was_paused = os.path.exists(paths.PAUSE) or os.path.exists(paths.PAUSED)
    try:
        print("pausando worker ao fim do bloco...")
        paused = service.pause_and_wait()
    except TimeoutError as exc:
        print(f"erro: {exc}", file=sys.stderr)
        if not was_paused:
            service.resume()
        return 1
    except KeyboardInterrupt:
        print("cancelado", file=sys.stderr)
        if not was_paused:
            service.resume()
        return 130

    try:
        state = load_state(paths.STATE)
        keys = auth_failed_keys(state)
        if not keys:
            print("nada a resetar")
            return 0
        for key in keys:
            state[key]["attempts"] = 0
        save_state(paths.STATE, state)
        print(f"tentativas resetadas: {len(keys)}")
        return 0
    finally:
        if paused and not was_paused:
            service.resume()
