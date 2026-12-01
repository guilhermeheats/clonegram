import os
import subprocess


def forward(part_path, dest, thread, env, timeout, log_path=None, dry_run=False):
    """Executa tdl forward; devolve (returncode, timed_out)."""
    cmd = [
        "tdl",
        "forward",
        "--from",
        part_path,
        "--to",
        f'{{Peer:"{dest}",Thread:{thread}}}',
        "--mode",
        "clone",
        "--delay",
        "200ms",
        "--silent",
        "--threads",
        "2",
        "--pool",
        "4",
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


def export_topic(chat_id, thread, out_path):
    return subprocess.run(
        [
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
        ],
        capture_output=True,
        text=True,
    )


def download(url, outdir):
    os.makedirs(outdir, exist_ok=True)
    return subprocess.run(
        ["tdl", "dl", "-u", url, "-d", outdir],
        capture_output=True,
        text=True,
    )


def chat_ls(out_path):
    with open(out_path, "w", encoding="utf-8") as f:
        return subprocess.run(
            ["tdl", "chat", "ls", "-o", "json"],
            stdout=f,
            stderr=subprocess.DEVNULL,
        )


def export_chat(chat_id, out_path):
    return subprocess.run(
        [
            "tdl",
            "chat",
            "export",
            "-c",
            str(chat_id),
            "--all",
            "--raw",
            "-o",
            out_path,
        ],
        capture_output=True,
        text=True,
    )
