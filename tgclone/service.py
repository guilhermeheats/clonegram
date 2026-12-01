import os
import signal
import subprocess
import sys
import time

from . import paths

UNIT = os.environ.get("TGCLONE_UNIT", "tgclone.service")
SESSION = os.environ.get("TGCLONE_SESSION", "tgclone")


def _run(args, timeout=10):
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    except Exception:
        return None


def systemd_active():
    r = _run(["systemctl", "--user", "is-active", UNIT])
    return bool(r and r.stdout.strip() == "active")


def systemd_installed():
    r = _run(["systemctl", "--user", "cat", UNIT])
    return bool(r and r.returncode == 0)


def tmux_active():
    r = _run(["tmux", "has-session", "-t", SESSION])
    return bool(r and r.returncode == 0)


def pid():
    try:
        value = int(open(paths.PID, encoding="utf-8").read().strip())
        return value if os.path.exists(f"/proc/{value}") else None
    except Exception:
        return None


def tdl_running():
    r = _run(["pgrep", "-x", "tdl"])
    return bool(r and r.returncode == 0)


def running():
    return bool(pid() or systemd_active() or tmux_active())


def request_pause():
    open(paths.PAUSE, "w", encoding="utf-8").close()


def resume():
    for path in (paths.PAUSE, paths.PAUSED):
        try:
            os.remove(path)
        except OSError:
            pass


def pause_and_wait(timeout=7200):
    """Pausa ao fim do bloco; devolve True se estava rodando."""
    if not running():
        return False
    request_pause()
    deadline = time.time() + timeout
    while time.time() < deadline:
        if os.path.exists(paths.PAUSED) and not tdl_running():
            return True
        time.sleep(2)
    raise TimeoutError("timeout aguardando a pausa")


def start():
    if systemd_installed():
        r = _run(["systemctl", "--user", "start", UNIT])
        return 0 if r and r.returncode == 0 else 1
    print("erro: unit systemd não instalada; use ./tgclone.sh start", file=sys.stderr)
    return 1


def stop():
    if systemd_active():
        r = _run(["systemctl", "--user", "stop", UNIT], timeout=7200)
        return 0 if r and r.returncode == 0 else 1
    value = pid()
    if value:
        try:
            os.kill(value, signal.SIGTERM)
        except OSError:
            pass
        for _ in range(120):
            if not os.path.exists(f"/proc/{value}"):
                break
            time.sleep(1)
    if tmux_active():
        _run(["tmux", "kill-session", "-t", SESSION])
    resume()
    return 0
