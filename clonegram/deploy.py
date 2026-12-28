import os
import shutil
import subprocess

from . import config, install, paths, service

RUNTIMES = [
    ("systemd", "systemd (host)"),
    ("docker", "Docker"),
    ("podman", "Podman"),
    ("lxc", "LXC (system container)"),
]
MODES = [
    ("auto", "hybrid (RAM when it fits, otherwise disk)"),
    ("tmpfs", "tmpfs (RAM, fails if it does not fit)"),
    ("disk", "disk"),
]


def _ask(title, options, default="1"):
    print(title)
    for idx, (_, label) in enumerate(options, start=1):
        print(f"  {idx}) {label}")
    answer = input(f"choice [{default}]: ").strip() or default
    try:
        return options[int(answer) - 1][0]
    except (ValueError, IndexError):
        raise SystemExit("invalid option")


def container_args(runtime, tmp_mode):
    args = [
        runtime,
        "run",
        "-d",
        "--name",
        "clonegram",
        "--restart",
        "on-failure:5",
        "--stop-timeout",
        "120",
        "--health-cmd",
        "python -m clonegram status --json",
        "--health-interval",
        "60s",
        "--health-timeout",
        "20s",
        "--health-retries",
        "3",
        "--user",
        f"{os.getuid()}:{os.getgid()}",
        "-e",
        "CLONEGRAM_DIR=/data",
        "-e",
        "CLONEGRAM_ENV_FILE=/config/env",
        "-e",
        "CLONEGRAM_BOT_TOKEN_FILE=/config/bot.token",
        "-e",
        f"CLONEGRAM_TMP_MODE={tmp_mode}",
        "-e",
        "HOME=/home/clonegram",
        "-v",
        f"{paths.BASE}:/data",
        "-v",
        f"{os.path.expanduser('~')}/.tdl:/home/clonegram/.tdl",
        "-v",
        f"{config.env_file_path()}:/config/env:ro",
        "-v",
        f"{paths.BOT_TOKEN}:/config/bot.token:ro",
        "--tmpfs",
        "/dev/shm:size=512m",
        "clonegram:local",
        "worker",
    ]
    if runtime == "podman":
        args.insert(3, "--userns=keep-id")
    return args


def _run(cmd, dry_run):
    print(" ".join(cmd))
    if dry_run:
        return 0
    return subprocess.run(cmd).returncode


def _preflight():
    required = (
        ("data directory", paths.BASE),
        ("env file", config.env_file_path()),
        ("bot token", paths.BOT_TOKEN),
        ("repository", install.REPO),
    )
    missing = [label for label, path in required if not os.path.exists(path)]
    if missing:
        print("error: missing: " + ", ".join(missing))
        return False
    return True


def _container_exists(runtime):
    try:
        proc = subprocess.run(
            [runtime, "container", "inspect", "clonegram"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except OSError:
        return False
    return proc.returncode == 0


def run(runtime=None, tmp_mode=None, yes=False, dry_run=False):
    config.load_env_file()
    if runtime is None:
        runtime = _ask("Runtime:", RUNTIMES)
    if tmp_mode is None:
        tmp_mode = _ask("Temp mode:", MODES)

    if runtime == "systemd":
        if dry_run:
            print(f"[dry] install --start --tmp-mode {tmp_mode}")
            return 0
        return install.run(start=True, tmp_mode=tmp_mode)

    if runtime == "lxc":
        print("LXC: guide at docs/container.md; requires LXC installed and root.")
        return 2

    if runtime not in ("docker", "podman"):
        raise SystemExit("invalid runtime")
    if not os.path.isfile(os.path.join(install.REPO, "Dockerfile")):
        print(
            "error: Docker/Podman deploy requires a repository checkout "
            "(Dockerfile missing)"
        )
        return 1
    if not shutil.which(runtime):
        if not dry_run:
            print(f"error: {runtime} not installed")
            return 1
        print(f"[dry] {runtime} not installed; showing the command")

    if not _preflight():
        return 1
    if not dry_run and _container_exists(runtime):
        print(
            "error: container 'clonegram' already exists; remove it with "
            f"'{runtime} rm -f clonegram' or use another name"
        )
        return 1

    build = [runtime, "build", "-t", "clonegram:local", install.REPO]
    if _run(build, dry_run) != 0:
        return 1

    was_running = service.running()
    if was_running and not yes:
        answer = input("host worker is active; stop it to start the container? [y/N] ")
        if answer.strip().lower() not in ("y", "yes"):
            print("canceled")
            return 0
    if was_running and not dry_run:
        if service.stop() != 0:
            print("error: could not stop the host worker")
            return 1

    rc = _run(container_args(runtime, tmp_mode), dry_run)
    if rc != 0 and was_running and not dry_run:
        print("error: container failed; restarting host worker")
        service.start()
    return rc
