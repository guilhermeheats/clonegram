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
    ("auto", "híbrido (RAM quando cabe, senão disco)"),
    ("tmpfs", "tmpfs (RAM, falha se não couber)"),
    ("disk", "disco"),
]


def _ask(title, options, default="1"):
    print(title)
    for idx, (_, label) in enumerate(options, start=1):
        print(f"  {idx}) {label}")
    answer = input(f"escolha [{default}]: ").strip() or default
    try:
        return options[int(answer) - 1][0]
    except (ValueError, IndexError):
        raise SystemExit("opção inválida")


def container_args(runtime, tmp_mode):
    args = [
        runtime,
        "run",
        "-d",
        "--name",
        "tgclone",
        "--restart",
        "unless-stopped",
        "--user",
        f"{os.getuid()}:{os.getgid()}",
        "-e",
        "TGCLONE_DIR=/data",
        "-e",
        "TGCLONE_ENV_FILE=/config/env",
        "-e",
        "TGCLONE_BOT_TOKEN_FILE=/config/bot.token",
        "-e",
        f"TGCLONE_TMP_MODE={tmp_mode}",
        "-e",
        "HOME=/home/tgclone",
        "-v",
        f"{paths.BASE}:/data",
        "-v",
        f"{os.path.expanduser('~')}/.tdl:/home/tgclone/.tdl",
        "-v",
        f"{config.env_file_path()}:/config/env:ro",
        "-v",
        f"{paths.BOT_TOKEN}:/config/bot.token:ro",
        "--tmpfs",
        "/dev/shm:size=512m",
        "tgclone:local",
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


def run(runtime=None, tmp_mode=None, yes=False, dry_run=False):
    config.load_env_file()
    if runtime is None:
        runtime = _ask("Runtime:", RUNTIMES)
    if tmp_mode is None:
        tmp_mode = _ask("Modo de temp:", MODES)

    if runtime == "systemd":
        if dry_run:
            print(f"[dry] install --start --tmp-mode {tmp_mode}")
            return 0
        return install.run(start=True, tmp_mode=tmp_mode)

    if runtime == "lxc":
        print("LXC: guia em docs/container.md; requer LXC instalado e root.")
        return 2

    if runtime not in ("docker", "podman"):
        raise SystemExit("runtime inválido")
    if not shutil.which(runtime):
        if not dry_run:
            print(f"erro: {runtime} não instalado")
            return 1
        print(f"[dry] {runtime} não instalado; mostrando o comando")

    if service.running():
        if not yes:
            answer = input(
                "worker do host está ativo; parar para subir o container? [s/N] "
            )
            if answer.strip().lower() not in ("s", "sim", "y", "yes"):
                print("cancelado")
                return 0
        if not dry_run:
            service.stop()

    build = [runtime, "build", "-t", "tgclone:local", install.REPO]
    if _run(build, dry_run) != 0:
        return 1
    return _run(container_args(runtime, tmp_mode), dry_run)
