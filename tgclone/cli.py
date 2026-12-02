import argparse
import fcntl
import json
import os
import re
import shutil
import subprocess
import sys

from . import (
    bootstrap,
    config,
    deep,
    deploy,
    install,
    paths,
    repair,
    reset,
    service,
    verify,
    worker,
)
from .state import load as load_state
from .telegram.bot import Bot

HOME = os.path.expanduser("~")
UNIT = os.environ.get("TGCLONE_UNIT", "tgclone.service")
SESSION = os.environ.get("TGCLONE_SESSION", "tgclone")


def _run(args, timeout=10):
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    except Exception:
        return None


def _json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def _valid_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            json.load(f)
        return True
    except Exception:
        return False


def _pid():
    try:
        pid = int(open(paths.PID).read().strip())
        if not os.path.exists(f"/proc/{pid}"):
            return None
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            cmdline = f.read().replace(b"\0", b" ").decode("utf-8", "replace")
        if "tgclone" not in cmdline and "forward_blocks.py" not in cmdline:
            return None
        return pid
    except Exception:
        return None


def _tail_line(path):
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - 4096))
            lines = f.read().decode("utf-8", "replace").splitlines()
            return lines[-1] if lines else ""
    except OSError:
        return ""


def _latest_log():
    if os.path.exists(paths.LOG):
        return paths.LOG
    try:
        logs = [
            os.path.join(paths.LOG_DIR, name)
            for name in os.listdir(paths.LOG_DIR)
            if name.endswith(".log")
        ]
    except OSError:
        return None
    return max(logs, key=os.path.getmtime) if logs else None


def _systemd_active():
    r = _run(["systemctl", "--user", "is-active", UNIT])
    return bool(r and r.stdout.strip() == "active")


def _tmux_active():
    r = _run(["tmux", "has-session", "-t", SESSION])
    return bool(r and r.returncode == 0)


def _tdl_info():
    r = _run(["pgrep", "-x", "tdl", "-a"])
    if not r or r.returncode != 0 or not r.stdout.strip():
        return None, None, None
    line = r.stdout.strip().splitlines()[0]
    m = re.search(r"parts2/(\d+)/(\d+)\.json", line)
    sid = int(m.group(1)) if m else None
    part = int(m.group(2)) if m else None
    tmp = None
    try:
        with open(f"/proc/{line.split()[0]}/environ", "rb") as f:
            env = f.read().split(b"\0")
        for item in env:
            if item.startswith(b"TMPDIR="):
                tmp = "ram" if b"/dev/shm" in item else "disk"
    except OSError:
        pass
    return sid, part, tmp


def collect_status():
    state = load_state(paths.STATE)
    manifest = _json(paths.MANIFEST, [])
    if not isinstance(manifest, list):
        manifest = []

    total_parts = len(manifest)
    total_bytes = sum(p.get("bytes", 0) for p in manifest)
    manifest_by_key = {f"{p['sid']}:{p['name']}": p for p in manifest}
    done = [
        p
        for key, p in manifest_by_key.items()
        if state.get(key, {}).get("status") == "done"
    ]
    done_parts = len(done)
    done_bytes = sum(p.get("bytes", 0) for p in done)
    failed = sum(
        1 for key in manifest_by_key if state.get(key, {}).get("status") == "failed"
    )

    pid = _pid()
    manager = "none"
    if _systemd_active():
        manager = "systemd"
    elif _tmux_active():
        manager = "tmux"
    elif pid:
        manager = "process"
    running = manager != "none"

    sid, part, tmp = _tdl_info()
    uptime = ""
    if pid:
        r = _run(["ps", "-o", "etimes=", "-p", str(pid)])
        if r and r.returncode == 0 and r.stdout.strip():
            secs = int(r.stdout.strip())
            uptime = f"{secs // 3600}h{(secs % 3600) // 60:02d}min"

    log_path = _latest_log()
    last = _tail_line(log_path) if log_path else ""
    paused = os.path.exists(paths.PAUSE) or os.path.exists(paths.PAUSED)

    percent = (done_bytes / total_bytes * 100) if total_bytes else 0
    return {
        "running": running,
        "paused": paused,
        "manager": manager,
        "pid": pid or "",
        "uptime": uptime,
        "sid": sid,
        "part": part,
        "tmp": tmp or "",
        "done_parts": done_parts,
        "total_parts": total_parts,
        "done_bytes": done_bytes,
        "total_bytes": total_bytes,
        "percent": round(percent, 2),
        "failed_parts": failed,
        "last": last,
    }


def cmd_status(args):
    st = collect_status()
    if args.json:
        print(json.dumps(st, ensure_ascii=False))
    else:
        if st["running"]:
            extra = f", há {st['uptime']}" if st["uptime"] else ""
            state = "PAUSADO" if st["paused"] else "RODANDO"
            print(f"worker:   {state} ({st['manager']}{extra})")
        else:
            print("worker:   PARADO")
        if st["sid"] is not None:
            tmp = f" (temp: {st['tmp']})" if st["tmp"] else ""
            print(f"parte:    sid {st['sid']} parte {st['part']}{tmp}")
        print(
            f"progresso: {st['done_parts']}/{st['total_parts']} partes "
            f"({st['percent']:.2f}%) | "
            f"{st['done_bytes'] / 1024**3:.2f} GiB / "
            f"{st['total_bytes'] / 1024**4:.2f} TiB"
        )
        print(f"falhas:   {st['failed_parts']} partes")
        if st["last"]:
            print(f"ultima:   {st['last']}")
    return 0 if st["running"] else 1


def cmd_pause(args):
    if getattr(args, "wait", False):
        try:
            paused = service.pause_and_wait()
        except TimeoutError as exc:
            print(f"erro: {exc}", file=sys.stderr)
            return 1
        if paused:
            print("worker pausado")
        else:
            print("worker não está rodando")
        return 0
    service.request_pause()
    print("pausa solicitada; o worker para após o bloco atual")
    return 0


def cmd_resume(_args):
    service.resume()
    print("retomado")
    return 0


def _with_pause(fn):
    paused = service.pause_and_wait()
    try:
        return fn()
    finally:
        if paused:
            service.resume()


def cmd_verify(args):
    return _with_pause(lambda: verify.run(args.sid))


def cmd_repair(args):
    return _with_pause(
        lambda: repair.run(args.sid, args.yes, getattr(args, "force_extras", False))
    )


def cmd_deep(args):
    return _with_pause(lambda: deep.run(args.sid, args.max_mb, args.limit, args.all))


def cmd_reset(args):
    try:
        paused = service.pause_and_wait()
    except TimeoutError as exc:
        print(f"erro: {exc}", file=sys.stderr)
        return 1
    try:
        return reset.run(args.sid, args.yes, getattr(args, "force", False))
    finally:
        if paused and not getattr(args, "no_restart", False):
            service.resume()


def cmd_start(args):
    if getattr(args, "dry_run", False):
        return worker.run(["--dry-run"])
    return service.start()


def cmd_stop(_args):
    return service.stop()


def cmd_restart(_args):
    rc = service.stop()
    if rc != 0:
        return rc
    return service.start()


def cmd_logs(args):
    if not os.path.exists(paths.LOG):
        print(f"erro: {paths.LOG} ausente", file=sys.stderr)
        return 1
    cmd = ["tail", "-n", str(args.n)]
    if args.follow:
        cmd.append("-f")
    cmd.append(paths.LOG)
    try:
        return subprocess.call(cmd)
    except OSError as exc:
        print(f"erro: {exc}", file=sys.stderr)
        return 1


def cmd_tui(_args):
    from . import tui

    return tui.run()


def cmd_install(args):
    return install.run(
        args.start, args.force, args.dry_run, args.unit_name, args.tmp_mode
    )


def cmd_bootstrap(args):
    return _with_pause(
        lambda: bootstrap.run(
            args.force,
            args.skip_export,
            args.split,
            args.block_gb,
            args.block_mb,
        )
    )


def cmd_deploy(args):
    return deploy.run(args.runtime, args.tmp_mode, args.yes, args.dry_run)


def cmd_worker(args):
    argv = []
    if args.once:
        argv.append("--once")
    if args.dry_run:
        argv.append("--dry-run")
    return worker.run(argv)


def cmd_doctor(_args):
    fails = 0
    warns = 0

    def ok(msg):
        print(f"[ok]   {msg}")

    def warn(msg):
        nonlocal warns
        warns += 1
        print(f"[warn] {msg}")

    def fail(msg):
        nonlocal fails
        fails += 1
        print(f"[fail] {msg}")

    print("== dependências ==")
    if shutil.which("tdl"):
        r = _run(["tdl", "version"])
        ok("tdl: " + (r.stdout.splitlines()[0] if r and r.stdout else "ok"))
    else:
        fail("tdl não encontrado no PATH")
    if sys.version_info >= (3, 10):
        ok(f"python3: {sys.version.split()[0]}")
    else:
        fail("python3 < 3.10")
    for binary in ("jq", "curl"):
        if shutil.which(binary):
            ok(f"{binary} ok")
        else:
            warn(f"{binary} ausente (opcional)")

    print("== configuração ==")
    env_file = config.env_file_path()
    token_file = os.environ.get("TGCLONE_BOT_TOKEN_FILE") or os.path.join(
        HOME, ".config/tgclone/bot.token"
    )
    if os.path.exists(env_file):
        mode = oct(os.stat(env_file).st_mode & 0o777)[2:]
        ok(f"env modo {mode}") if mode == "600" else warn(f"env modo {mode}")
        if config.chat_id() and config.raw_chat_id():
            ok("ids do destino configurados")
        else:
            fail(f"TGCLONE_CHAT_ID/TGCLONE_RAW_CHAT_ID vazios em {env_file}")
    else:
        fail(f"env ausente: {env_file}")

    bot = None
    if os.path.exists(token_file) and os.path.getsize(token_file) > 0:
        mode = oct(os.stat(token_file).st_mode & 0o777)[2:]
        ok(f"token modo {mode}") if mode == "600" else warn(f"token modo {mode}")
        bot = Bot.from_file(token_file, config.chat_id())
    else:
        fail(f"token do bot ausente: {token_file}")

    if bot and config.chat_id():
        me = bot.get_me()
        if me.get("ok"):
            ok(f"bot: @{me['result'].get('username')}")
            chat = bot.get_chat()
            if chat.get("ok") and chat["result"].get("is_forum"):
                ok(f"destino: {chat['result'].get('title')} (fórum)")
            else:
                fail("getChat do destino falhou ou não é fórum")
            member = bot.get_member(me["result"]["id"])
            status = (member.get("result") or {}).get("status")
            if status == "creator":
                ok("bot é criador do destino")
            elif status == "administrator":
                result = member.get("result") or {}
                if result.get("can_manage_topics"):
                    ok("bot pode gerenciar tópicos")
                else:
                    fail("bot sem can_manage_topics")
                if result.get("can_delete_messages"):
                    ok("bot pode apagar mensagens")
                else:
                    warn("bot sem can_delete_messages")
            else:
                fail("bot não é administrador do destino")
        else:
            fail("getMe falhou (token inválido?)")

    print("== dados ==")
    for name, path in (
        ("parts2-manifest.json", paths.MANIFEST),
        ("dest-topics.json", paths.TOPICS),
        ("forward-state.json", paths.STATE),
        ("signatures.json", paths.SIGS),
    ):
        if not os.path.exists(path):
            warn(f"{name} ausente")
        elif _valid_json(path):
            ok(name)
        else:
            fail(f"{name} inválido")
    if os.path.exists(paths.MANIFEST) and _valid_json(paths.MANIFEST):
        manifest = _json(paths.MANIFEST, [])
        if isinstance(manifest, list):
            semmax = sum(1 for p in manifest if p.get("max_bytes") is None)
            if semmax:
                warn("manifesto sem max_bytes; rode scripts/add_max_bytes.py")
            else:
                ok("max_bytes presente")
    if os.path.exists(os.path.join(HOME, ".tdl", "data", "default")):
        ok("sessão tdl presente")
    else:
        warn("sessão tdl ausente (rode tdl login -T qr)")

    print("== recursos ==")
    try:
        free = shutil.disk_usage(paths.BASE).free // (1024**3)
        ok(f"disco: {free} GiB livres") if free > 5 else warn(f"disco: {free} GiB")
    except OSError as exc:
        fail(f"disco: {exc}")
    try:
        shm = shutil.disk_usage("/dev/shm").free // (1024**2)
        ok(f"shm: {shm} MiB livres") if shm > 200 else warn(f"shm: {shm} MiB")
    except OSError as exc:
        warn(f"shm: {exc}")
    try:
        with open("/proc/meminfo", encoding="utf-8") as f:
            mem = 0
            for line in f:
                if line.startswith("MemAvailable:"):
                    mem = int(line.split()[1]) // 1024
        ok(f"RAM: {mem} MiB disponíveis") if mem > 1536 else warn(f"RAM: {mem} MiB")
    except OSError:
        warn("não foi possível ler MemAvailable")

    print("== execução ==")
    enabled = _run(["systemctl", "--user", "is-enabled", UNIT])
    active = _run(["systemctl", "--user", "is-active", UNIT])
    linger = _run(
        ["loginctl", "show-user", os.environ.get("USER", ""), "-p", "Linger", "--value"]
    )
    ok(
        "systemd habilitado"
    ) if enabled and enabled.stdout.strip() == "enabled" else warn(
        "systemd não habilitado"
    )
    ok(
        "worker ativo (systemd)"
    ) if active and active.stdout.strip() == "active" else warn("worker parado")
    ok(
        "linger habilitado (boot)"
    ) if linger and linger.stdout.strip() == "yes" else warn("linger desabilitado")

    try:
        with open(paths.LOCK, "w", encoding="utf-8") as fh:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        ok("lock livre")
    except OSError:
        ok("lock em uso (worker ativo)")
    if _run(["pgrep", "-x", "tdl"]) and _run(["pgrep", "-x", "tdl"]).returncode == 0:
        warn("há tdl em execução; login não verificado")

    print()
    if fails:
        print(f"resultado: {fails} falha(s), {warns} aviso(s)")
        return 1
    print(f"resultado: ok ({warns} aviso(s))")
    return 0


def main(argv=None):
    config.load_env_file()
    if argv is None:
        argv = sys.argv[1:]
    if not argv:
        if not sys.stdin.isatty():
            print(
                "uso: tgclone <comando>; o modo interativo exige um TTY",
                file=sys.stderr,
            )
            return 2
        return deploy.run()
    parser = argparse.ArgumentParser(prog="tgclone")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("status")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("doctor")
    p.set_defaults(func=cmd_doctor)

    p = sub.add_parser("worker")
    p.add_argument("--once", action="store_true")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(func=cmd_worker)

    p = sub.add_parser("pause")
    p.add_argument("--wait", action="store_true")
    p.set_defaults(func=cmd_pause)

    p = sub.add_parser("resume")
    p.set_defaults(func=cmd_resume)

    p = sub.add_parser("start")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(func=cmd_start)

    p = sub.add_parser("stop")
    p.set_defaults(func=cmd_stop)

    p = sub.add_parser("restart")
    p.set_defaults(func=cmd_restart)

    p = sub.add_parser("logs")
    p.add_argument("n", nargs="?", type=int, default=20)
    p.add_argument("-f", "--follow", action="store_true")
    p.set_defaults(func=cmd_logs)

    p = sub.add_parser("install")
    p.add_argument("--start", action="store_true")
    p.add_argument("--force", action="store_true")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--unit-name", default="tgclone.service")
    p.add_argument("--tmp-mode", choices=["auto", "tmpfs", "disk"], default="auto")
    p.set_defaults(func=cmd_install)

    p = sub.add_parser("bootstrap")
    p.add_argument("--force", action="store_true")
    p.add_argument("--skip-export", action="store_true")
    p.add_argument("--split", dest="split", action="store_true")
    p.add_argument("--no-split", dest="split", action="store_false")
    p.set_defaults(split=None)
    p.add_argument("--block-gb", type=int)
    p.add_argument("--block-mb", type=int)
    p.set_defaults(func=cmd_bootstrap)

    p = sub.add_parser("deploy")
    p.add_argument(
        "--runtime",
        choices=[key for key, _ in deploy.RUNTIMES],
    )
    p.add_argument(
        "--tmp-mode",
        choices=[key for key, _ in deploy.MODES],
    )
    p.add_argument("-y", "--yes", action="store_true")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(func=cmd_deploy)

    p = sub.add_parser("tui")
    p.set_defaults(func=cmd_tui)

    p = sub.add_parser("verify-topic")
    p.add_argument("sid", type=int)
    p.set_defaults(func=cmd_verify)

    p = sub.add_parser("repair-topic")
    p.add_argument("sid", type=int)
    p.add_argument("-y", "--yes", action="store_true")
    p.add_argument("--force-extras", action="store_true")
    p.set_defaults(func=cmd_repair)

    p = sub.add_parser("deep-verify")
    p.add_argument("sid", type=int)
    p.add_argument("--max-mb", type=int, default=200)
    p.add_argument("--limit", type=int, default=5)
    p.add_argument("--all", action="store_true")
    p.add_argument("-y", "--yes", action="store_true")
    p.set_defaults(func=cmd_deep)

    p = sub.add_parser("reset-topic")
    p.add_argument("sid", type=int)
    p.add_argument("-y", "--yes", action="store_true")
    p.add_argument("--no-restart", action="store_true")
    p.add_argument("--force", action="store_true")
    p.set_defaults(func=cmd_reset)

    args = parser.parse_args(argv)
    return args.func(args)
