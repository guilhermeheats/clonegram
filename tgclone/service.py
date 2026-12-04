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


def request_restart():
    """Agenda restart sem bloquear. None quando a unit não existe."""
    if not systemd_installed():
        return None
    r = _run(["systemctl", "--user", "--no-block", "restart", UNIT])
    return bool(r and r.returncode == 0)


def resume():
    for path in (paths.PAUSE, paths.PAUSED):
        try:
            os.remove(path)
        except OSError:
            pass


def _paused_matches(worker_pid):
    try:
        with open(paths.PAUSED, encoding="utf-8") as f:
            paused_pid = int(f.read().strip())
    except (OSError, ValueError):
        return False
    return worker_pid is None or paused_pid == worker_pid


def pause_and_wait(timeout=7200):
    """Pausa ao fim do bloco; devolve True se estava rodando."""
    if not running():
        return False
    worker_pid = pid()
    if (
        os.path.exists(paths.PAUSED)
        and not tdl_running()
        and _paused_matches(worker_pid)
    ):
        return True
    try:
        os.remove(paths.PAUSED)
    except OSError:
        pass
    request_pause()
    deadline = time.time() + timeout
    while time.time() < deadline:
        if (
            os.path.exists(paths.PAUSED)
            and not tdl_running()
            and _paused_matches(worker_pid)
        ):
            return True
        time.sleep(2)
    raise TimeoutError("timeout aguardando a pausa")


def start():
    if not systemd_installed():
        print(
            "erro: unit systemd não instalada; use ./tgclone.sh install",
            file=sys.stderr,
        )
        return 1
    if tdl_running():
        print("erro: já existe um tdl ativo; pare antes de iniciar", file=sys.stderr)
        return 1
    r = _run(["systemctl", "--user", "start", UNIT])
    if not r or r.returncode != 0:
        return 1
    time.sleep(1)
    if not systemd_active():
        print("erro: serviço não ficou ativo após start", file=sys.stderr)
        return 1
    return 0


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
    had_tmux = tmux_active()
    if had_tmux:
        _run(["tmux", "kill-session", "-t", SESSION])
    if value or had_tmux:
        # só mata tdl quando há um worker nosso identificado; evita pkill global
        if tdl_running():
            _run(["pkill", "-TERM", "-x", "tdl"])
            time.sleep(1)
            if tdl_running():
                _run(["pkill", "-KILL", "-x", "tdl"])
    resume()
    return 0
