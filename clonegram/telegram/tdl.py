import os
import signal
import subprocess
import time

from .. import tuning

AUTH_MARKERS = (
    "not authorized",
    "auth_key",
    "please login",
    "unauthorized",
    "session revoked",
)
CANCEL_GRACE = 15.0
TIMEOUT_GRACE = 1.0


def auth_error_line(text):
    """Devolve a linha que indica perda de autorização, se houver."""
    for line in (text or "").splitlines():
        low = line.lower()
        if any(marker in low for marker in AUTH_MARKERS):
            return line.strip()
    return ""


def _signal_group(proc, sig):
    try:
        os.killpg(proc.pid, sig)
    except ProcessLookupError:
        pass
    except OSError:
        try:
            proc.send_signal(sig)
        except OSError:
            pass


def _stop_process(proc, grace):
    _signal_group(proc, signal.SIGTERM)
    try:
        proc.wait(timeout=max(0.0, grace))
    except subprocess.TimeoutExpired:
        _signal_group(proc, signal.SIGKILL)
        proc.wait()
        return
    if _group_alive(proc.pid):
        _signal_group(proc, signal.SIGKILL)


def _group_alive(pgid):
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    return True


def _run_cancellable(
    cmd, env, timeout, log=None, cancel=None, cancel_grace=CANCEL_GRACE
):
    stdout = log if log is not None else None
    stderr = subprocess.STDOUT if log is not None else None
    proc = subprocess.Popen(
        cmd,
        stdout=stdout,
        stderr=stderr,
        env=env,
        start_new_session=True,
    )
    started = time.monotonic()
    try:
        while True:
            rc = proc.poll()
            if rc is not None:
                return rc, False, False
            if cancel is not None and cancel():
                _stop_process(proc, cancel_grace)
                return proc.returncode, False, True
            if time.monotonic() - started >= timeout:
                _stop_process(proc, TIMEOUT_GRACE)
                return 124, True, False
            time.sleep(0.1)
    except BaseException:
        _stop_process(proc, TIMEOUT_GRACE)
        raise


def forward(
    part_path,
    dest,
    thread,
    env,
    timeout,
    log_path=None,
    dry_run=False,
    options=None,
    cancel=None,
    cancel_grace=CANCEL_GRACE,
):
    """Executa tdl forward; devolve (returncode, timed_out, cancelled)."""
    opts = options or tuning.effective()[0]
    cmd = [
        "tdl",
        "forward",
        "--from",
        part_path,
        "--to",
        f'{{Peer:"{dest}",Thread:{thread}}}',
        "--mode",
        "clone",
        "--threads",
        str(opts["threads"]),
        "--pool",
        str(opts["pool"]),
        "--limit",
        str(opts["limit"]),
        "--delay",
        str(opts["delay"]),
        "--silent",
        "--disable-progress-ps",
    ]
    if dry_run:
        cmd.append("--dry-run")
        return _run_cancellable(
            cmd,
            env,
            timeout,
            cancel=cancel,
            cancel_grace=cancel_grace,
        )

    os.makedirs(os.path.dirname(log_path), exist_ok=True)
    with open(log_path, "w", encoding="utf-8") as log:
        return _run_cancellable(
            cmd,
            env,
            timeout,
            log=log,
            cancel=cancel,
            cancel_grace=cancel_grace,
        )


def run(args, env=None, timeout=None):
    return subprocess.run(
        ["tdl", *args], capture_output=True, text=True, env=env, timeout=timeout
    )


def _timeout_result(cmd, exc):
    return subprocess.CompletedProcess(cmd, 124, "", f"timeout após {exc.timeout}s")


def export_topic(chat_id, thread, out_path, timeout=600):
    cmd = [
        "tdl",
        "chat",
        "export",
        "-c",
        str(chat_id),
        "--topic",
        str(thread),
        "--all",
        "--raw",
        "-o",
        out_path,
    ]
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        return _timeout_result(cmd, exc)


def download(url, outdir, timeout=3 * 3600):
    os.makedirs(outdir, exist_ok=True)
    cmd = ["tdl", "dl", "-u", url, "-d", outdir]
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        return _timeout_result(cmd, exc)


def chat_ls(out_path, timeout=600):
    cmd = ["tdl", "chat", "ls", "-o", "json"]
    with open(out_path, "w", encoding="utf-8") as f:
        try:
            return subprocess.run(
                cmd,
                stdout=f,
                stderr=subprocess.DEVNULL,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired as exc:
            return _timeout_result(cmd, exc)


def export_chat(chat_id, out_path, timeout=3 * 3600):
    cmd = [
        "tdl",
        "chat",
        "export",
        "-c",
        str(chat_id),
        "--all",
        "--raw",
        "-o",
        out_path,
    ]
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        return _timeout_result(cmd, exc)
