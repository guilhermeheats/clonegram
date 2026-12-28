import getpass
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

from . import alert, config, paths, service, systemd_units
from .atomic import atomic_write_text
from .telegram.bot import Bot

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UNIT_TEMPLATE = systemd_units.template("clonegram.service")
UNIT_NAME_RE = re.compile(r"^[A-Za-z0-9_.@-]+\.(service|socket|timer)$")
HOME = os.path.expanduser("~")


def _valid_unit_name(name):
    value = str(name)
    return (
        bool(UNIT_NAME_RE.fullmatch(value))
        and not value.startswith("-")
        and ".." not in value
    )


def _deps():
    required = ["tdl"]
    if _is_checkout():
        required.append("python3")
    missing = [b for b in required if not shutil.which(b)]
    if missing:
        raise SystemExit("erro: ausente(s) no PATH: " + ", ".join(missing))


def _systemctl(*args):
    try:
        return subprocess.run(["systemctl", *args], capture_output=True, text=True)
    except FileNotFoundError as exc:
        raise SystemExit("erro: systemctl não encontrado") from exc


def _set_unit(unit_name):
    service.UNIT = unit_name
    try:
        from . import cli
    except ImportError:
        return
    cli.UNIT = unit_name


def _write_env(source, dest, chat):
    config.update_env(
        {
            "CLONEGRAM_SOURCE_ID": source,
            "CLONEGRAM_DEST_ID": dest,
            "CLONEGRAM_CHAT_ID": chat,
            "CLONEGRAM_RAW_CHAT_ID": dest,
        }
    )
    os.environ["CLONEGRAM_SOURCE_ID"] = str(source)
    os.environ["CLONEGRAM_DEST_ID"] = str(dest)
    os.environ["CLONEGRAM_CHAT_ID"] = str(chat)
    os.environ["CLONEGRAM_RAW_CHAT_ID"] = str(dest)


def _prompt_env():
    source = input("CLONEGRAM_SOURCE_ID (origem, sem -100): ").strip()
    dest = input("CLONEGRAM_DEST_ID (destino, sem -100): ").strip()
    chat = input("CLONEGRAM_CHAT_ID (destino, -100...): ").strip()
    if not source.isdigit() or not dest.isdigit():
        raise SystemExit("erro: source/dest devem ser numéricos")
    if not chat.startswith("-100") or not chat[4:].isdigit():
        raise SystemExit("erro: chat deve começar com -100")
    _write_env(source, dest, chat)


def _validate_bot(chat_id):
    if not chat_id:
        raise SystemExit("erro: CLONEGRAM_CHAT_ID vazio")
    bot = Bot.from_file(paths.BOT_TOKEN, chat_id)
    me = bot.get_me()
    if not me.get("ok"):
        raise SystemExit("erro: token inválido (getMe)")
    chat = bot.get_chat()
    if not chat.get("ok") or not chat["result"].get("is_forum"):
        raise SystemExit("erro: destino não é fórum")
    member = bot.get_member(me["result"]["id"])
    result = member.get("result") or {}
    if not (
        result.get("status") == "creator"
        or (result.get("status") == "administrator" and result.get("can_manage_topics"))
    ):
        raise SystemExit("erro: bot precisa ser admin com can_manage_topics")
    return me


def _write_token(path, token):
    atomic_write_text(path, token, mode=0o600)


def _local_bin_dir():
    return Path(HOME) / ".local" / "bin"


def _wrapper_path():
    return _local_bin_dir() / "clonegram"


def _wrapper_text():
    script = shlex.quote(os.path.join(REPO, "clonegram.sh"))
    return f'#!/bin/sh\nset -eu\nexec {script} "$@"\n'


def _local_bin_in_path():
    target = os.path.normpath(str(_local_bin_dir()))
    entries = os.environ.get("PATH", "").split(os.pathsep)
    return any(
        entry and os.path.normpath(os.path.expanduser(entry)) == target
        for entry in entries
    )


def _install_wrapper(dry_run=False):
    dest = _wrapper_path()
    if dry_run:
        print("[dry] criaria ~/.local/bin/clonegram")
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(str(dest), _wrapper_text(), mode=0o755)
    return dest


def _is_checkout():
    return os.path.isfile(os.path.join(REPO, "clonegram.sh"))


def _unit_text(unit_name, tmp_mode):
    if tmp_mode not in ("auto", "tmpfs", "disk"):
        raise ValueError("tmp_mode inválido")
    text = systemd_units.render_unit_text(UNIT_TEMPLATE, REPO, paths.BASE)
    base_safe = systemd_units.escape_value(paths.BASE, "base")
    line = f"Environment=CLONEGRAM_DIR={base_safe}"
    text = text.replace(
        line,
        f"{line}\nEnvironment=CLONEGRAM_TMP_MODE={tmp_mode}",
        1,
    )
    return text


def run(
    start=False,
    force=False,
    dry_run=False,
    unit_name="clonegram.service",
    tmp_mode="auto",
    alerts=True,
):
    if not _valid_unit_name(unit_name):
        print(f"erro: unit-name inválido: {unit_name}", file=sys.stderr)
        return 2
    config.load_env_file()
    _deps()

    env_path = config.env_file_path()
    if not os.path.exists(env_path) or force:
        if dry_run:
            print(f"[dry] criaria {env_path}")
        else:
            _prompt_env()
    else:
        print(f"env existente: {env_path}")

    if (
        not os.path.exists(paths.BOT_TOKEN)
        or os.path.getsize(paths.BOT_TOKEN) == 0
        or force
    ):
        if dry_run:
            print(f"[dry] pediria token e salvaria em {paths.BOT_TOKEN}")
        else:
            token = getpass.getpass("Bot token: ").strip()
            if not token:
                raise SystemExit("erro: token vazio")
            _write_token(paths.BOT_TOKEN, token)
            print(f"token salvo: {paths.BOT_TOKEN}")
    else:
        print(f"token existente: {paths.BOT_TOKEN}")

    if dry_run:
        print(f"[dry] validaria bot e escreveria ~/.config/systemd/user/{unit_name}")
        print("[dry] daemon-reload, enable e linger")
        if _is_checkout():
            _install_wrapper(dry_run=True)
            if not _local_bin_in_path():
                print(
                    "aviso: ~/.local/bin não está no PATH; "
                    "adicione-o para usar 'clonegram'",
                    file=sys.stderr,
                )
        else:
            print("[dry] wrapper local não criado; usando console script do pacote")
        if alerts:
            print(
                "[dry] alertas: timer 5 min; aviso para enviar /start ao bot "
                "e rodar clonegram alert setup"
            )
        else:
            print("[dry] alertas: desabilitados (--no-alerts)")
        if start:
            print("[dry] iniciaria o serviço")
        return 0

    me = _validate_bot(config.chat_id())
    if _is_checkout():
        wrapper = _install_wrapper()
        print(f"wrapper instalado: {wrapper}")
        if not _local_bin_in_path():
            print(
                "aviso: ~/.local/bin não está no PATH; "
                "adicione-o para usar 'clonegram'",
                file=sys.stderr,
            )
    else:
        print("wrapper local não criado; usando console script do pacote")
    os.makedirs(paths.BASE, exist_ok=True)
    unit_dir = Path(HOME) / ".config/systemd/user"
    unit_dir.mkdir(parents=True, exist_ok=True)
    unit_path = unit_dir / unit_name
    atomic_write_text(str(unit_path), _unit_text(unit_name, tmp_mode), mode=0o644)

    reload = _systemctl("--user", "daemon-reload")
    if reload.returncode != 0:
        print(f"erro: daemon-reload: {reload.stderr.strip()}")
        return 1
    enable = _systemctl("--user", "enable", unit_name)
    if enable.returncode != 0:
        print(f"erro: enable: {enable.stderr.strip()}")
        return 1
    user = os.environ.get("USER", "")
    if user:
        try:
            linger = subprocess.run(
                ["loginctl", "enable-linger", user],
                capture_output=True,
                text=True,
            )
            if linger.returncode != 0:
                print(f"aviso: linger: {linger.stderr.strip()}")
        except FileNotFoundError:
            print("aviso: loginctl não encontrado; linger não habilitado")

    _set_unit(unit_name)
    print(f"unit instalada: {unit_path}")
    print(f"bot: @{me['result'].get('username')}")

    if alerts:
        username = (me.get("result") or {}).get("username", "seu_bot")
        print("alertas: timer a cada 5 min")
        print(f"aviso: abra https://t.me/{username} e envie /start para receber")
        print("       depois rode: clonegram alert setup")
        if alert.install() != 0:
            print("aviso: timer de alertas não instalado", file=sys.stderr)
    else:
        print("alertas: desabilitados (--no-alerts)")

    if start:
        return service.start()
    return 0
