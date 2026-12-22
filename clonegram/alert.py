import glob
import json
import os
import shutil
import subprocess
import sys
import time
from collections import deque

from . import auth, config, paths, service, systemd_units
from .atomic import atomic_write_json
from .lock import FileLock
from .state import load as load_state
from .state import valid_worker_state
from .telegram.bot import Bot
from .telegram.tdl import auth_error_line

HOME = os.path.expanduser("~")
UNIT_DIR = os.path.join(HOME, ".config/systemd/user")
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SERVICE_TEMPLATE = os.path.join(REPO, "scripts", "clonegram-alert.service")
TIMER_TEMPLATE = os.path.join(REPO, "scripts", "clonegram-alert.timer")

COOLDOWNS = {
    "down": 30 * 60,
    "auth": 6 * 3600,
    "failures": 3600,
    "stalled": 4 * 3600,
    "disk": 6 * 3600,
}
FAILURE_DELTA = 5
FAILURE_TOTAL = 20
STALL_SECONDS = 4 * 3600
DISK_FREE_MIN = 10 << 30
DISK_PCT_MIN = 10.0


def _tail(path, n):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return list(deque(f, maxlen=n))
    except OSError:
        return []


def _last_line(path):
    lines = _tail(path, 1)
    return lines[0].strip() if lines else ""


def auth_error():
    lines = []
    logs = glob.glob(os.path.join(paths.LOG_DIR, "*.log"))
    if logs:
        latest = max(logs, key=os.path.getmtime)
        lines += _tail(latest, 80)
    if os.path.exists(paths.PAUSE) or os.path.exists(paths.PAUSED):
        lines += _tail(paths.LOG, 20)
    for line in reversed(lines):
        found = auth_error_line(line)
        if found:
            return found
    return ""


def snapshot(now=None):
    now = int(now if now is not None else time.time())
    state = load_state(paths.STATE)
    worker_state = valid_worker_state(
        load_state_file(paths.WORKER_STATE),
        paths.MANIFEST,
    )
    failed = sum(1 for value in state.values() if value.get("status") == "failed")
    done_values = [value for value in state.values() if value.get("status") == "done"]
    try:
        usage = shutil.disk_usage(paths.BASE)
        disk_free = usage.free
        disk_total = usage.total
        disk_pct = (disk_free / disk_total * 100) if disk_total else 100.0
    except OSError:
        disk_free = disk_total = None
        disk_pct = 100.0
    return {
        "now": now,
        "failed": failed,
        "done": len(done_values),
        "done_ts": max((value.get("ts", 0) for value in done_values), default=0),
        "enabled": service.is_enabled(),
        "installed": service.systemd_installed(),
        "active": service.running(),
        "paused": os.path.exists(paths.PAUSE) or os.path.exists(paths.PAUSED),
        "completed": worker_state.get("state") == "complete",
        "worker_state": worker_state,
        "auth": auth_error(),
        "last_line": _last_line(paths.LOG),
        "disk_free": disk_free,
        "disk_total": disk_total,
        "disk_pct": disk_pct,
    }


def conditions(snap, now):
    completed = bool(snap.get("completed"))
    down = bool(
        snap["installed"]
        and str(snap["enabled"]).startswith("enabled")
        and not snap["active"]
        and not snap["paused"]
        and not completed
    )
    auth = bool(snap["auth"])
    stalled = bool(
        snap["active"]
        and not snap["paused"]
        and not completed
        and snap["done_ts"]
        and now - snap["done_ts"] > STALL_SECONDS
    )
    disk = bool(
        snap.get("disk_free") is not None
        and (
            snap["disk_free"] < DISK_FREE_MIN
            or snap.get("disk_pct", 100.0) < DISK_PCT_MIN
        )
    )
    return {"down": down, "auth": auth, "stalled": stalled, "disk": disk}


def evaluate(snap, prev, now):
    sent = prev.get("sent", {})
    active = prev.get("active", {})
    last = prev.get("last", {})
    current = conditions(snap, now)
    rules = []
    for name, value in current.items():
        if value and now - int(sent.get(name, 0)) >= COOLDOWNS[name]:
            rules.append(name)
        elif not value and active.get(name):
            rules.append(f"recovered:{name}")
    delta = snap["failed"] - int(last.get("failed", snap["failed"]))
    failures = delta >= FAILURE_DELTA or (snap["failed"] >= FAILURE_TOTAL and delta > 0)
    if failures and not current["auth"]:
        if now - int(sent.get("failures", 0)) >= COOLDOWNS["failures"]:
            rules.append("failures")
    return rules


def format_message(snap, rules):
    lines = []
    for rule in rules:
        if rule == "down":
            lines.append("⚠️ CloneGram: worker PARADO")
            lines.append("A unit está habilitada, mas o worker não está ativo.")
            if (snap.get("worker_state") or {}).get("state") == "failed_exhausted":
                lines.append("Há partes com tentativas esgotadas.")
        elif rule == "auth":
            lines.append("🔑 CloneGram: tdl SEM AUTORIZAÇÃO")
            lines.append(f"Log: {snap['auth'][:200]}")
            lines.append("Rode: ./clonegram.sh login (ou envie /resume no bot)")
        elif rule == "failures":
            lines.append(f"❗ CloneGram: {snap['failed']} falhas no estado")
        elif rule == "stalled":
            lines.append("⏸ CloneGram: sem bloco concluído há mais de 4h")
        elif rule == "disk":
            free = (snap.get("disk_free") or 0) / 2**30
            total = (snap.get("disk_total") or 0) / 2**30
            pct = snap.get("disk_pct", 0)
            lines.append("💾 CloneGram: pouco espaço em disco")
            lines.append(f"Livre: {free:.1f} GiB de {total:.1f} GiB ({pct:.1f}%)")
            lines.append(f"Caminho: {paths.BASE}")
        elif rule.startswith("recovered:"):
            name = rule.split(":", 1)[1]
            lines.append(f"✅ CloneGram: recuperado ({name})")
    lines.append("")
    lines.append(f"Progresso: {snap['done']} partes, {snap['failed']} falhas")
    if snap["last_line"]:
        lines.append(f"Último: {snap['last_line'][:200]}")
    return "\n".join(lines)


def load_state_file(path=None):
    try:
        with open(path or paths.ALERT_STATE, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save_state_file(data, path=None):
    path = path or paths.ALERT_STATE
    atomic_write_json(path, data, ensure_ascii=False)


def _run(args, timeout=30):
    try:
        result = subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=systemd_units.locale_env(),
        )
    except Exception as exc:
        return False, str(exc)
    return result.returncode == 0, (result.stdout or result.stderr).strip()


def _systemctl(*args):
    ok, output = _run(["systemctl", "--user", *args])
    return ok, output


def _resume_command(text):
    parts = (text or "").strip().split()
    if not parts:
        return False
    command = parts[0].lower().split("@", 1)[0]
    return command == "/resume"


def _poll_auth_updates(bot, chat_id, paused_data, prev):
    offset = prev.get("auth_offset")
    if not isinstance(offset, int):
        offset = None
    try:
        result = bot.get_updates(offset=offset, limit=100, timeout=0)
    except Exception as exc:
        print(f"aviso: getUpdates auth falhou: {exc}", file=sys.stderr)
        return None, offset
    if not isinstance(result, dict) or not result.get("ok"):
        detail = result.get("description") if isinstance(result, dict) else result
        print(f"aviso: getUpdates auth falhou: {detail}", file=sys.stderr)
        return None, offset
    updates = result.get("result") or []
    next_offset = offset
    candidate = None
    pause_ts = paused_data.get("ts") or 0
    for update in updates:
        if not isinstance(update, dict):
            continue
        update_id = update.get("update_id")
        if not isinstance(update_id, int):
            continue
        message = update.get("message")
        if isinstance(message, dict):
            chat = message.get("chat") or {}
            date = message.get("date") or 0
            if (
                chat.get("id") == chat_id
                and date >= pause_ts
                and _resume_command(message.get("text"))
            ):
                candidate = update
                next_offset = update_id
                break
        next_offset = update_id + 1
    return candidate, next_offset


def _send_reply(bot, chat_id, thread_id, text):
    try:
        result = bot.send_message(
            text,
            chat_id=chat_id,
            thread_id=thread_id or None,
        )
    except Exception as exc:
        print(f"aviso: resposta auth falhou: {exc}", file=sys.stderr)
        return False
    if not isinstance(result, dict) or not result.get("ok"):
        desc = result.get("description") if isinstance(result, dict) else result
        print(f"aviso: resposta auth falhou: {desc}", file=sys.stderr)
        return False
    return True


def _same_pause(current, paused_data):
    return bool(
        current
        and current.get("pid") == paused_data.get("pid")
        and current.get("ts") == paused_data.get("ts")
    )


def _reply_pause_changed(bot, chat_id, thread_id, update_id, keep_offset, current):
    if (
        not current
        and not os.path.exists(paths.PAUSE)
        and not os.path.exists(paths.PAUSED)
    ):
        reply = "✅ CloneGram: worker já foi retomado."
    elif not current:
        reply = "⏸ CloneGram: pausa manual mantida; worker não retomado."
    else:
        reply = "⏸ CloneGram: pausa alterada; worker não retomado."
    delivered = _send_reply(bot, chat_id, thread_id, reply)
    consumed = (
        update_id + 1 if delivered and isinstance(update_id, int) else keep_offset
    )
    return delivered, False, consumed


def _handle_auth_resume(bot, chat_id, thread_id, candidate, paused_data):
    update_id = candidate.get("update_id")
    keep_offset = update_id if isinstance(update_id, int) else None
    lock = FileLock(paths.TDL_AUTH_LOCK)
    if not lock.acquire():
        return False, False, keep_offset
    try:
        current = service.auth_paused()
        if not _same_pause(current, paused_data):
            return _reply_pause_changed(
                bot, chat_id, thread_id, update_id, keep_offset, current
            )
        ok, detail = auth.check_session()
        current = service.auth_paused()
        if not _same_pause(current, paused_data):
            return _reply_pause_changed(
                bot, chat_id, thread_id, update_id, keep_offset, current
            )
        if ok:
            service.resume()
            reply = "✅ CloneGram: sessão tdl autenticada; worker retomado."
            resumed = True
        else:
            reply = (
                "❌ CloneGram: tdl ainda sem autorização "
                f"({detail}); rode clonegram login."
            )
            resumed = False
        delivered = _send_reply(bot, chat_id, thread_id, reply)
        if resumed:
            consumed = update_id + 1 if isinstance(update_id, int) else keep_offset
        else:
            consumed = (
                update_id + 1
                if delivered and isinstance(update_id, int)
                else keep_offset
            )
        return delivered or resumed, resumed, consumed
    finally:
        lock.release()


def check(dry_run=False):
    config.load_env_file()
    lock = FileLock(paths.ALERT_STATE + ".lock")
    if not dry_run and not lock.acquire():
        if lock.busy:
            print("erro: outro alert check em execução", file=sys.stderr)
        else:
            print(f"erro: lock do alerta: {lock.error}", file=sys.stderr)
        return 1
    try:
        now = int(time.time())
        prev = load_state_file()
        auth_handled = False
        auth_resumed = False
        auth_offset = prev.get("auth_offset")
        if not dry_run:
            paused_data = service.auth_paused()
            chat = config.alert_chat_id()
            if paused_data and chat:
                try:
                    bot = Bot.from_file(paths.BOT_TOKEN, chat)
                    candidate, next_offset = _poll_auth_updates(
                        bot, chat, paused_data, prev
                    )
                    if next_offset is not None:
                        auth_offset = next_offset
                    if candidate is not None:
                        handled, resumed, consumed_offset = _handle_auth_resume(
                            bot,
                            chat,
                            config.alert_thread_id(),
                            candidate,
                            paused_data,
                        )
                        if consumed_offset is not None:
                            auth_offset = consumed_offset
                        auth_handled = auth_handled or handled
                        auth_resumed = auth_resumed or resumed
                except Exception as exc:
                    print(f"aviso: auth resume: {exc}", file=sys.stderr)
        snap = snapshot(now)
        if auth_resumed:
            snap["auth"] = ""
        rules = evaluate(snap, prev, now)
        if auth_handled:
            rules = [rule for rule in rules if rule not in ("auth", "recovered:auth")]
        text = format_message(snap, rules) if rules else "sem alertas"
        if dry_run:
            print(text)
            return 0

        new_state = {
            "last": {
                "failed": snap["failed"],
                "done": snap["done"],
                "done_ts": snap["done_ts"],
            },
            "sent": dict(prev.get("sent", {})),
            "active": conditions(snap, now),
        }
        if isinstance(auth_offset, int):
            new_state["auth_offset"] = auth_offset
        if rules:
            chat = config.alert_chat_id()
            thread = config.alert_thread_id()
            if not chat:
                print("aviso: chat de alerta não configurado; alerta não enviado")
                return 0
            bot = Bot.from_file(paths.BOT_TOKEN, chat)
            result = bot.send_message(text, chat_id=chat, thread_id=thread or None)
            if not result.get("ok"):
                print(
                    f"erro: sendMessage: {result.get('description')}",
                    file=sys.stderr,
                )
                return 1
            for rule in rules:
                if rule in COOLDOWNS:
                    new_state["sent"][rule] = now
            print("alerta enviado: " + ", ".join(rules))
        save_state_file(new_state)
        return 0
    finally:
        if not dry_run:
            lock.release()


def test():
    config.load_env_file()
    chat = config.alert_chat_id()
    if not chat:
        print(
            "erro: nenhum chat de alerta; rode clonegram alert setup",
            file=sys.stderr,
        )
        return 1
    bot = Bot.from_file(paths.BOT_TOKEN, chat)
    result = bot.send_message(
        "✅ CloneGram: teste de alerta",
        chat_id=chat,
        thread_id=config.alert_thread_id() or None,
    )
    if not result.get("ok"):
        print(f"erro: {result.get('description')}", file=sys.stderr)
        return 1
    print("teste enviado")
    return 0


def status():
    config.load_env_file()
    state = load_state_file()
    ok, timer = _systemctl("is-active", "clonegram-alert.timer")
    print(f"chat:     {config.alert_chat_id() or '-'}")
    print(f"thread:   {config.alert_thread_id() or '-'}")
    print(f"timer:    {timer or '?'}")
    print(f"last:     {state.get('last', {})}")
    print(f"sent:     {state.get('sent', {})}")
    print(f"active:   {state.get('active', {})}")
    return 0 if ok or timer == "inactive" else 1


def setup(forum=False):
    config.load_env_file()
    explicit = os.environ.get("CLONEGRAM_ALERT_CHAT_ID")
    if explicit and not forum:
        bot = Bot.from_file(paths.BOT_TOKEN, explicit)
        chat = bot.get_chat(explicit)
        if chat.get("ok"):
            info = chat["result"]
            name = info.get("username") or info.get("title") or explicit
            print(f"chat de alerta atual: {info.get('type')} {name}")
            return 0
        print("aviso: chat configurado inválido; tentando o DM", file=sys.stderr)

    bot = Bot.from_file(paths.BOT_TOKEN, config.chat_id())
    if forum:
        result = bot.create_topic("CloneGram Alertas")
        if not result.get("ok"):
            print(
                f"erro: createForumTopic: {result.get('description')}",
                file=sys.stderr,
            )
            return 1
        thread = result["result"]["message_thread_id"]
        config.update_env(
            {
                "CLONEGRAM_ALERT_CHAT_ID": str(config.chat_id()),
                "CLONEGRAM_ALERT_THREAD_ID": str(thread),
            }
        )
        os.environ["CLONEGRAM_ALERT_CHAT_ID"] = str(config.chat_id())
        os.environ["CLONEGRAM_ALERT_THREAD_ID"] = str(thread)
        print(f"tópico criado: thread {thread}")
        return 0

    updates = bot.get_updates(limit=100)
    if not updates.get("ok"):
        print(
            f"erro: getUpdates: {updates.get('description')}",
            file=sys.stderr,
        )
        return 1
    for update in reversed(updates.get("result", [])):
        message = update.get("message") or update.get("edited_message") or {}
        chat = message.get("chat") or {}
        if chat.get("type") != "private":
            continue
        chat_id = chat["id"]
        config.update_env(
            {"CLONEGRAM_ALERT_CHAT_ID": str(chat_id)},
            remove=("CLONEGRAM_ALERT_THREAD_ID",),
        )
        os.environ["CLONEGRAM_ALERT_CHAT_ID"] = str(chat_id)
        os.environ.pop("CLONEGRAM_ALERT_THREAD_ID", None)
        print(f"DM capturado: @{chat.get('username', '?')} ({chat_id})")
        return 0

    me = bot.get_me()
    username = (me.get("result") or {}).get("username", "seu_bot")
    print("não encontrei um /start recente.", file=sys.stderr)
    print(
        f"abra https://t.me/{username} no Telegram, envie /start e rode de novo:",
        file=sys.stderr,
    )
    print("  clonegram alert setup", file=sys.stderr)
    return 1


def _unit_text(path):
    return systemd_units.render_unit_text(path, REPO, paths.BASE)


def install():
    try:
        systemd_units.write_units(
            UNIT_DIR,
            (
                ("clonegram-alert.service", SERVICE_TEMPLATE, None),
                ("clonegram-alert.timer", TIMER_TEMPLATE, None),
            ),
            REPO,
            paths.BASE,
        )
    except (OSError, ValueError) as exc:
        print(f"erro: instalar unit: {exc}", file=sys.stderr)
        return 1
    ok, detail = systemd_units.enable_timer(_systemctl, "clonegram-alert.timer")
    if not ok:
        print(f"erro: {detail}", file=sys.stderr)
        return 1
    config.load_env_file()
    if not os.environ.get("CLONEGRAM_ALERT_CHAT_ID"):
        print("aviso: sem chat de alerta definido.", file=sys.stderr)
        print(
            "abra o bot, envie /start e rode: clonegram alert setup",
            file=sys.stderr,
        )
    print("timer de alertas instalado (5 min)")
    return 0


def uninstall():
    errors = systemd_units.remove_units(
        _systemctl,
        UNIT_DIR,
        ("clonegram-alert.service", "clonegram-alert.timer"),
        "clonegram-alert.timer",
    )
    if errors:
        for error in errors:
            print(f"erro: {error}", file=sys.stderr)
        return 1
    print("timer de alertas removido")
    return 0
