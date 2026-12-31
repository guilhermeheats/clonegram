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
        raise SystemExit("error: missing from PATH: " + ", ".join(missing))


def _systemctl(*args):
    try:
        return subprocess.run(["systemctl", *args], capture_output=True, text=True)
    except FileNotFoundError as exc:
        raise SystemExit("error: systemctl not found") from exc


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
    source = input("CLONEGRAM_SOURCE_ID (source, without -100): ").strip()
    dest = input("CLONEGRAM_DEST_ID (destination, without -100): ").strip()
    chat = input("CLONEGRAM_CHAT_ID (destination, -100...): ").strip()
    if not source.isdigit() or not dest.isdigit():
        raise SystemExit("error: source/dest must be numeric")
    if not chat.startswith("-100") or not chat[4:].isdigit():
        raise SystemExit("error: chat must start with -100")
    _write_env(source, dest, chat)


def _validate_bot(chat_id):
    if not chat_id:
        raise SystemExit("error: CLONEGRAM_CHAT_ID is empty")
    bot = Bot.from_file(paths.BOT_TOKEN, chat_id)
    me = bot.get_me()
    if not me.get("ok"):
        raise SystemExit("error: invalid token (getMe)")
    chat = bot.get_chat()
    if not chat.get("ok") or not chat["result"].get("is_forum"):
        raise SystemExit("error: destination is not a forum")
    member = bot.get_member(me["result"]["id"])
    result = member.get("result") or {}
    if not (
        result.get("status") == "creator"
        or (result.get("status") == "administrator" and result.get("can_manage_topics"))
    ):
        raise SystemExit("error: bot must be admin with can_manage_topics")
    return me


def _write_token(path, token):
    atomic_write_text(path, token, mode=0o600)


def _local_bin_dir():
    return Path(HOME) / ".local" / "bin"


def _unit_dir():
    return Path(paths.user_unit_dir())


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
        print("[dry] would create ~/.local/bin/clonegram")
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(str(dest), _wrapper_text(), mode=0o755)
    return dest


def _is_checkout():
    return os.path.isfile(os.path.join(REPO, "clonegram.sh"))


def _unit_text(unit_name, tmp_mode):
    if tmp_mode not in ("auto", "tmpfs", "disk"):
        raise ValueError("invalid tmp_mode")
    text = systemd_units.render_unit_text(UNIT_TEMPLATE, REPO, paths.BASE)
    assignment = systemd_units.env_assignment("CLONEGRAM_DIR", paths.BASE, "base")
    line = f"Environment={assignment}"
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
        print(f"error: invalid unit-name: {unit_name}", file=sys.stderr)
        return 2
    config.load_env_file()
    _deps()

    env_path = config.env_file_path()
    if not dry_run:
        paths.ensure_private_dir(paths.config_dir())
    if not os.path.exists(env_path) or force:
        if dry_run:
            print(f"[dry] would create {env_path}")
        else:
            _prompt_env()
    else:
        print(f"existing env: {env_path}")

    if (
        not os.path.exists(paths.BOT_TOKEN)
        or os.path.getsize(paths.BOT_TOKEN) == 0
        or force
    ):
        if dry_run:
            print(f"[dry] would prompt for token and save it to {paths.BOT_TOKEN}")
        else:
            token = getpass.getpass("Bot token: ").strip()
            if not token:
                raise SystemExit("error: empty token")
            _write_token(paths.BOT_TOKEN, token)
            print(f"token saved: {paths.BOT_TOKEN}")
    else:
        print(f"existing token: {paths.BOT_TOKEN}")

    if dry_run:
        print(f"[dry] would validate bot and write {_unit_dir() / unit_name}")
        print("[dry] daemon-reload, enable and linger")
        if _is_checkout():
            _install_wrapper(dry_run=True)
            if not _local_bin_in_path():
                print(
                    "warning: ~/.local/bin is not in PATH; add it to use 'clonegram'",
                    file=sys.stderr,
                )
        else:
            print("[dry] local wrapper not created; using package console script")
        if alerts:
            print(
                "[dry] alerts: 5 min timer; reminder to send /start to the bot "
                "and run clonegram alert setup"
            )
        else:
            print("[dry] alerts: disabled (--no-alerts)")
        if start:
            print("[dry] would start the service")
        return 0

    me = _validate_bot(config.chat_id())
    if _is_checkout():
        wrapper = _install_wrapper()
        print(f"wrapper installed: {wrapper}")
        if not _local_bin_in_path():
            print(
                "warning: ~/.local/bin is not in PATH; add it to use 'clonegram'",
                file=sys.stderr,
            )
    else:
        print("local wrapper not created; using package console script")
    paths.ensure_private_dir(paths.BASE)
    unit_dir = _unit_dir()
    unit_dir.mkdir(parents=True, exist_ok=True)
    unit_path = unit_dir / unit_name
    atomic_write_text(str(unit_path), _unit_text(unit_name, tmp_mode), mode=0o644)

    reload = _systemctl("--user", "daemon-reload")
    if reload.returncode != 0:
        print(f"error: daemon-reload: {reload.stderr.strip()}")
        return 1
    enable = _systemctl("--user", "enable", unit_name)
    if enable.returncode != 0:
        print(f"error: enable: {enable.stderr.strip()}")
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
                print(f"warning: linger: {linger.stderr.strip()}")
        except FileNotFoundError:
            print("warning: loginctl not found; linger not enabled")

    _set_unit(unit_name)
    print(f"unit installed: {unit_path}")
    print(f"bot: @{me['result'].get('username')}")

    if alerts:
        username = (me.get("result") or {}).get("username", "your_bot")
        print("alerts: timer every 5 min")
        print(f"warning: open https://t.me/{username} and send /start to receive")
        print("       then run: clonegram alert setup")
        if alert.install() != 0:
            print("warning: alerts timer not installed", file=sys.stderr)
    else:
        print("alerts: disabled (--no-alerts)")

    if start:
        return service.start()
    return 0
