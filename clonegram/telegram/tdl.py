import os
import subprocess

from .. import tuning

AUTH_MARKERS = (
    "not authorized",
    "auth_key",
    "please login",
    "unauthorized",
    "session revoked",
)


def auth_error_line(text):
    """Devolve a linha que indica perda de autorização, se houver."""
    for line in (text or "").splitlines():
        low = line.lower()
        if any(marker in low for marker in AUTH_MARKERS):
            return line.strip()
    return ""


def forward(
    part_path,
    dest,
    thread,
    env,
    timeout,
    log_path=None,
    dry_run=False,
    options=None,
):
    """Executa tdl forward; devolve (returncode, timed_out)."""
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
        try:
            return subprocess.run(cmd, env=env, timeout=timeout).returncode, False
        except subprocess.TimeoutExpired:
            return 124, True

    os.makedirs(os.path.dirname(log_path), exist_ok=True)
    with open(log_path, "w", encoding="utf-8") as log:
        try:
            rc = subprocess.run(
                cmd,
                stdout=log,
                stderr=subprocess.STDOUT,
                env=env,
                timeout=timeout,
            ).returncode
            return rc, False
        except subprocess.TimeoutExpired:
            return 124, True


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
