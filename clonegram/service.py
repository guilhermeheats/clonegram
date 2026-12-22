import json
import math
import os
import signal
import subprocess
import sys
import time

from . import config, paths
from .atomic import atomic_write_json

UNIT = os.environ.get("CLONEGRAM_UNIT", "clonegram.service")
SESSION = os.environ.get("CLONEGRAM_SESSION", "clonegram")
SYSTEMD_STOP_TIMEOUT = 180
PAUSE_MARGIN = 300


def _process_stop_wait():
    raw = os.environ.get("CLONEGRAM_STOP_GRACE")
    try:
        grace = float(raw) if raw else 15.0
    except (TypeError, ValueError):
        grace = 15.0
    if not math.isfinite(grace) or grace < 0:
        grace = 15.0
    return max(30, int(grace) + 15)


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


def _cmdline(pid_value):
    try:
        with open(f"/proc/{pid_value}/cmdline", "rb") as f:
            raw = f.read()
    except OSError:
        return []
    return [part for part in raw.decode("utf-8", "replace").split("\0") if part]


def is_worker_pid(pid_value):
    args = _cmdline(pid_value)
    if "worker" not in args:
        return False
    return any(
        os.path.basename(arg) == "clonegram"
        or (
            os.path.basename(arg) == "__main__.py"
            and os.path.basename(os.path.dirname(arg)) == "clonegram"
        )
        for arg in args
    )


def pid():
    try:
        with open(paths.PID, encoding="utf-8") as f:
            value = int(f.read().strip())
    except (OSError, ValueError):
        return None
    if value <= 0 or not is_worker_pid(value):
        return None
    return value


def worker_tdl_pids(worker_pid=None):
    value = worker_pid if worker_pid is not None else pid()
    if not value:
        return []
    r = _run(["pgrep", "-P", str(value), "-x", "tdl"])
    if not r or r.returncode != 0:
        return []
    pids = []
    for token in (r.stdout or "").split():
        if token.isdigit():
            pids.append(int(token))
    return pids


def _pid_is_tdl(pid_value):
    try:
        with open(f"/proc/{pid_value}/comm", encoding="utf-8") as f:
            return f.read().strip() == "tdl"
    except OSError:
        return False


def tdl_running():
    worker_pid = pid()
    if worker_pid:
        return bool(worker_tdl_pids(worker_pid))
    r = _run(["pgrep", "-x", "tdl"])
    return bool(r and r.returncode == 0)


def running():
    return bool(pid() or systemd_active() or tmux_active())


def _remove_file(path):
    try:
        os.remove(path)
    except OSError:
        pass


def request_pause():
    _remove_file(paths.AUTH_PAUSED)
    open(paths.PAUSE, "w", encoding="utf-8").close()


def request_auth_pause():
    try:
        atomic_write_json(
            paths.AUTH_PAUSED,
            {"pid": os.getpid(), "ts": int(time.time())},
            ensure_ascii=False,
        )
    except OSError:
        pass
    open(paths.PAUSE, "w", encoding="utf-8").close()
    try:
        with open(paths.PAUSED, "w", encoding="utf-8") as f:
            f.write(str(os.getpid()))
    except OSError:
        pass


def auth_paused():
    """Retorna {pid, ts} quando a pausa atual é por auth perdida."""
    try:
        with open(paths.AUTH_PAUSED, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    marker_pid = data.get("pid")
    marker_ts = data.get("ts")
    if not isinstance(marker_pid, int) or marker_pid <= 0:
        return {}
    if not isinstance(marker_ts, (int, float)):
        return {}
    if not os.path.exists(paths.PAUSE) or not os.path.exists(paths.PAUSED):
        return {}
    try:
        with open(paths.PAUSED, encoding="utf-8") as f:
            paused_pid = int(f.read().strip())
    except (OSError, ValueError):
        return {}
    if paused_pid != marker_pid:
        return {}
    worker_pid = pid()
    if worker_pid is not None and worker_pid != marker_pid:
        return {}
    return data


def request_restart():
    """Agenda restart sem bloquear. None quando a unit não existe."""
    if not systemd_installed():
        return None
    r = _run(["systemctl", "--user", "--no-block", "restart", UNIT])
    return bool(r and r.returncode == 0)


def is_enabled():
    """Estado de boot: enabled, disabled, masked, static, not-found..."""
    r = _run(["systemctl", "--user", "is-enabled", UNIT])
    if not r:
        return "unknown"
    value = (r.stdout or "").strip().splitlines()
    return value[0] if value else "unknown"


def linger_enabled():
    user = os.environ.get("USER", "")
    if not user:
        return None
    r = _run(["loginctl", "show-user", user, "-p", "Linger", "--value"])
    if not r or r.returncode != 0:
        return None
    value = (r.stdout or "").strip()
    if value == "yes":
        return True
    if value == "no":
        return False
    return None


def enable(now=False):
    if not systemd_installed():
        print(
            "erro: unit systemd não instalada; use clonegram install",
            file=sys.stderr,
        )
        return 1
    state = is_enabled()
    if state.startswith("enabled"):
        print("já habilitado no boot")
    else:
        r = _run(["systemctl", "--user", "enable", UNIT])
        if not r or r.returncode != 0:
            detail = (r.stderr or r.stdout).strip() if r else "systemctl falhou"
            print(f"erro: enable: {detail}", file=sys.stderr)
            return 1
        print("habilitado no boot")
    if linger_enabled() is False:
        print(
            "aviso: linger desabilitado; o serviço só sobe após login",
            file=sys.stderr,
        )
    if now:
        return start()
    return 0


def disable(now=False):
    if not systemd_installed():
        print(
            "erro: unit systemd não instalada; use clonegram install", file=sys.stderr
        )
        return 1
    state = is_enabled()
    if state in ("disabled", "not-found"):
        print("já desabilitado no boot")
    else:
        r = _run(["systemctl", "--user", "disable", UNIT])
        if not r or r.returncode != 0:
            detail = (r.stderr or r.stdout).strip() if r else "systemctl falhou"
            print(f"erro: disable: {detail}", file=sys.stderr)
            return 1
        print("desabilitado no boot")
    if now:
        rc = stop()
        if rc != 0:
            print(
                "aviso: desabilitado, mas o serviço não parou",
                file=sys.stderr,
            )
        return rc
    return 0


def service_state():
    installed = systemd_installed()
    return {
        "unit": UNIT,
        "installed": installed,
        "active": systemd_active() if installed else False,
        "enabled": is_enabled() if installed else "unknown",
        "linger": linger_enabled() if installed else None,
    }


BOOT_LABELS = {
    "enabled": "habilitado",
    "enabled-runtime": "habilitado (runtime)",
    "disabled": "desabilitado",
    "masked": "mascarado",
    "masked-runtime": "mascarado (runtime)",
    "static": "estático",
    "not-found": "não encontrado",
    "unknown": "?",
}


def boot_label(state):
    return BOOT_LABELS.get(state, state)


_CACHE = {}


def _cached(key, fn, ttl=10):
    now = time.monotonic()
    entry = _CACHE.get(key)
    if entry and now - entry[0] < ttl:
        return entry[1]
    value = fn()
    _CACHE[key] = (now, value)
    return value


def is_enabled_cached(ttl=10):
    return _cached("enabled", is_enabled, ttl)


def linger_enabled_cached(ttl=10):
    return _cached("linger", linger_enabled, ttl)


def resume():
    for path in (paths.PAUSE, paths.PAUSED, paths.AUTH_PAUSED):
        _remove_file(path)


def _paused_matches(worker_pid):
    try:
        with open(paths.PAUSED, encoding="utf-8") as f:
            paused_pid = int(f.read().strip())
    except (OSError, ValueError):
        return False
    return worker_pid is None or paused_pid == worker_pid


def pause_timeout():
    return config.part_timeout() + PAUSE_MARGIN


def pause_and_wait(timeout=None):
    """Pausa ao fim do bloco; devolve True se estava rodando."""
    if timeout is None:
        timeout = pause_timeout()
    if not running():
        return False
    worker_pid = pid()
    if (
        os.path.exists(paths.PAUSED)
        and not tdl_running()
        and _paused_matches(worker_pid)
    ):
        _remove_file(paths.AUTH_PAUSED)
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
            "erro: unit systemd não instalada; use ./clonegram.sh install",
            file=sys.stderr,
        )
        return 1
    if systemd_active():
        return 0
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
        r = _run(
            ["systemctl", "--user", "stop", UNIT],
            timeout=SYSTEMD_STOP_TIMEOUT,
        )
        rc = 0 if r and r.returncode == 0 else 1
        if rc == 0:
            resume()
        return rc
    value = pid()
    tdl_pids = worker_tdl_pids(value) if value else []
    if value:
        try:
            os.kill(value, signal.SIGTERM)
        except OSError:
            pass
        for _ in range(_process_stop_wait()):
            if not os.path.exists(f"/proc/{value}"):
                break
            time.sleep(1)
    had_tmux = tmux_active()
    if had_tmux:
        _run(["tmux", "kill-session", "-t", SESSION])
    if tdl_pids:
        for tdl_pid in tdl_pids:
            if _pid_is_tdl(tdl_pid):
                try:
                    os.kill(tdl_pid, signal.SIGTERM)
                except OSError:
                    pass
        time.sleep(1)
        for tdl_pid in tdl_pids:
            if _pid_is_tdl(tdl_pid):
                try:
                    os.kill(tdl_pid, signal.SIGKILL)
                except OSError:
                    pass
    resume()
    if value and os.path.exists(f"/proc/{value}"):
        return 1
    return 0
