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
        ("diretório de dados", paths.BASE),
        ("env file", config.env_file_path()),
        ("token do bot", paths.BOT_TOKEN),
        ("repositório", install.REPO),
    )
    missing = [label for label, path in required if not os.path.exists(path)]
    if missing:
        print("erro: ausente(s): " + ", ".join(missing))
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
    if not os.path.isfile(os.path.join(install.REPO, "Dockerfile")):
        print(
            "erro: deploy Docker/Podman exige checkout do repositório "
            "(Dockerfile ausente)"
        )
        return 1
    if not shutil.which(runtime):
        if not dry_run:
            print(f"erro: {runtime} não instalado")
            return 1
        print(f"[dry] {runtime} não instalado; mostrando o comando")

    if not _preflight():
        return 1
    if not dry_run and _container_exists(runtime):
        print(
            "erro: container 'clonegram' já existe; remova com "
            f"'{runtime} rm -f clonegram' ou use outro nome"
        )
        return 1

    build = [runtime, "build", "-t", "clonegram:local", install.REPO]
    if _run(build, dry_run) != 0:
        return 1

    was_running = service.running()
    if was_running and not yes:
        answer = input(
            "worker do host está ativo; parar para subir o container? [s/N] "
        )
        if answer.strip().lower() not in ("s", "sim", "y", "yes"):
            print("cancelado")
            return 0
    if was_running and not dry_run:
        if service.stop() != 0:
            print("erro: não foi possível parar o worker do host")
            return 1

    rc = _run(container_args(runtime, tmp_mode), dry_run)
    if rc != 0 and was_running and not dry_run:
        print("erro: container falhou; retomando worker do host")
        service.start()
    return rc
