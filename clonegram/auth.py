import os
import shutil
import subprocess
import sys

from . import paths, service
from .lock import FileLock

LOGIN_TYPES = ("qr", "code", "desktop")
LOGIN_CHOICES = {
    "1": "qr",
    "qr": "qr",
    "2": "code",
    "code": "code",
    "3": "desktop",
    "desktop": "desktop",
}
LOGIN_PROMPT = (
    "Login type:\n  1) QR Code (default)\n  2) Code\n  3) Desktop\nChoice [1/qr]: "
)
VALIDATE_TIMEOUT = 120
VALIDATE_CMD = [
    "tdl",
    "--reconnect-timeout",
    "10s",
    "chat",
    "ls",
    "-o",
    "json",
]


def choose_login_type(input_fn=None, tty=None):
    if input_fn is None:
        input_fn = input
    if tty is None:
        tty = sys.stdin.isatty()
    if not tty:
        return "qr"
    while True:
        try:
            raw = input_fn(LOGIN_PROMPT)
        except EOFError:
            return "qr"
        value = raw.strip().lower()
        if not value:
            return "qr"
        choice = LOGIN_CHOICES.get(value)
        if choice:
            return choice
        print(
            "invalid option; use 1/qr, 2/code or 3/desktop",
            file=sys.stderr,
        )


def check_session(timeout=VALIDATE_TIMEOUT):
    """Validates the tdl session with a read-only command."""
    if shutil.which("tdl") is None:
        return False, "tdl not found in PATH"
    try:
        result = subprocess.run(
            VALIDATE_CMD,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return False, f"timeout ({timeout}s) validating tdl"
    except OSError as exc:
        return False, str(exc)
    if result.returncode == 0:
        return True, ""
    lines = (result.stderr or result.stdout or "").strip().splitlines()
    detail = lines[-1] if lines else f"exit {result.returncode}"
    return False, detail[:200]


def _worker_busy(force):
    if service.tdl_running():
        print(
            "error: a tdl process is running; pause/stop the worker first",
            file=sys.stderr,
        )
        return True
    paused = os.path.exists(paths.PAUSE) or os.path.exists(paths.PAUSED)
    if service.running() and not paused and not force:
        print(
            "error: worker is running; use clonegram pause --wait or --force",
            file=sys.stderr,
        )
        return True
    return False


def login(login_type=None, force=False, input_fn=None, tty=None):
    if login_type is None:
        login_type = choose_login_type(input_fn=input_fn, tty=tty)
    login_type = str(login_type).lower()
    if login_type not in LOGIN_TYPES:
        print(
            "error: invalid login type; use qr, code or desktop",
            file=sys.stderr,
        )
        return 2
    if shutil.which("tdl") is None:
        print("error: tdl not found in PATH", file=sys.stderr)
        return 1
    if _worker_busy(force):
        return 1
    lock = FileLock(paths.TDL_AUTH_LOCK)
    if not lock.acquire():
        if lock.busy:
            print("error: another tdl login/validation is running", file=sys.stderr)
        else:
            print(f"error: auth lock: {lock.error}", file=sys.stderr)
        return 1
    try:
        try:
            result = subprocess.run(["tdl", "login", "-T", login_type])
        except KeyboardInterrupt:
            print("canceled", file=sys.stderr)
            return 130
        except OSError as exc:
            print(f"error: tdl login: {exc}", file=sys.stderr)
            return 1
        if result.returncode != 0:
            print(
                f"error: tdl login failed (exit {result.returncode})",
                file=sys.stderr,
            )
            return result.returncode if result.returncode > 0 else 1
        print(
            "validating tdl session (usually ~1 min; 2 min timeout)...",
            flush=True,
        )
        ok, detail = check_session()
        if not ok:
            print(f"error: tdl chat ls failed: {detail}", file=sys.stderr)
            return 1
        if service.auth_paused():
            service.resume()
            print("authenticated; worker resumed")
            return 0
        if os.path.exists(paths.PAUSE) or os.path.exists(paths.PAUSED):
            print("authenticated; manual pause kept")
            return 0
        print("authenticated; tdl session valid")
        return 0
    finally:
        lock.release()
