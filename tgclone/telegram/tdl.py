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
