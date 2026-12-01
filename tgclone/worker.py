import argparse
import atexit
import json
import os
import shutil
import signal
import time

from . import config, paths
from .lock import WorkerLock
from .state import load as load_state
from .state import save as save_state
from .telegram.tdl import forward

STOP = False
MAX_ATTEMPTS = int(os.environ.get("TGCLONE_MAX_ATTEMPTS", 10))
RETRY_SLEEP = int(os.environ.get("TGCLONE_RETRY_SLEEP", 300))
PART_TIMEOUT = int(os.environ.get("TGCLONE_PART_TIMEOUT", 3 * 3600))
RAM_LIMIT = 100 << 20
MEM_RESERVE = 1536 << 20
TMP_MARGIN = 32 << 20


def choose_tmp(mode, max_bytes, shm_free, mem_available):
    """Decide entre RAM e disco e sinaliza tmpfs insuficiente.

    Retorna (use_ram, insufficient).
    """
    mode = (mode or "auto").lower()
    if mode == "disk":
        return False, False
    if mode in ("tmpfs", "ram"):
        return True, shm_free < max_bytes + TMP_MARGIN
    use = (
        max_bytes <= RAM_LIMIT
        and mem_available >= MEM_RESERVE
        and shm_free >= max_bytes + TMP_MARGIN
    )
    return use, False


def _on_stop(_signum, _frame):
    global STOP
    STOP = True


def mem_available():
    try:
        with open("/proc/meminfo", encoding="utf-8") as f:
            for line in f:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) * 1024
    except OSError:
        pass
    return 0


def clean_tmp():
    for d in (paths.TMP_DISK, paths.TMP_RAM):
        try:
            os.makedirs(d, exist_ok=True)
        except OSError:
            continue
        for name in os.listdir(d):
            if name.startswith("tdl_"):
                try:
                    os.remove(os.path.join(d, name))
                except OSError:
                    pass


def wait_if_paused():
    if STOP:
        return False
    if not os.path.exists(paths.PAUSE):
        return True
    with open(paths.PAUSED, "w", encoding="utf-8") as f:
        f.write(str(os.getpid()))
    while os.path.exists(paths.PAUSE) and not STOP:
        time.sleep(2)
    try:
        os.remove(paths.PAUSED)
    except OSError:
        pass
    return not STOP


def load_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def build_queue(parts, topics, state, topic_bytes):
    queue = []
    for p in parts:
        info = topics.get(str(p["sid"]))
        if not info or not info.get("thread_id"):
            continue
        key = f"{p['sid']}:{p['name']}"
        rec = state.get(key, {})
        if rec.get("status") == "done":
            continue
        if rec.get("status") == "failed" and rec.get("attempts", 0) >= MAX_ATTEMPTS:
            continue
        item = dict(p)
        item["key"] = key
        item["thread_id"] = info["thread_id"]
        item["attempts"] = rec.get("attempts", 0)
        queue.append(item)
    queue.sort(key=lambda p: (topic_bytes.get(p["sid"], 0), p["sid"], p["part"]))
    return queue


def run(argv=None):
    parser = argparse.ArgumentParser(prog="tgclone worker")
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--tmp-mode", choices=["auto", "tmpfs", "disk"])
    args = parser.parse_args(argv)

    if args.tmp_mode:
        os.environ["TGCLONE_TMP_MODE"] = args.tmp_mode
    tmp_mode = os.environ.get("TGCLONE_TMP_MODE", "auto")

    config.load_env_file()
    dest = str(config.require("TGCLONE_DEST_ID", config.dest_id()))

    if not os.path.exists(paths.MANIFEST):
        print(f"erro: {paths.MANIFEST} ausente", flush=True)
        return 1

    with WorkerLock():
        with open(paths.PID, "w", encoding="utf-8") as f:
            f.write(str(os.getpid()))

        def _remove_pid():
            try:
                os.remove(paths.PID)
            except OSError:
                pass

        atexit.register(_remove_pid)
        signal.signal(signal.SIGTERM, _on_stop)
        signal.signal(signal.SIGINT, _on_stop)

        os.makedirs(paths.LOG_DIR, exist_ok=True)
        clean_tmp()

        parts = load_json(paths.MANIFEST)
        topic_bytes = {}
        for p in parts:
            topic_bytes[p["sid"]] = topic_bytes.get(p["sid"], 0) + p["bytes"]

        pass_no = 0
        while True:
            if not wait_if_paused():
                print("parada solicitada; encerrando", flush=True)
                break
            pass_no += 1
            state = load_state(paths.STATE)
            queue = build_queue(parts, load_json(paths.TOPICS), state, topic_bytes)
            if not queue:
                print("nada pendente; encerrando", flush=True)
                break

            total_bytes = sum(p["bytes"] for p in queue)
            print(
                f"pass={pass_no} fila={len(queue)} partes, "
                f"{total_bytes / 1024**4:.2f} TiB",
                flush=True,
            )
            started = time.time()
            done_bytes = 0

            for n, p in enumerate(queue, start=1):
                if not wait_if_paused():
                    break
                info = load_json(paths.TOPICS).get(str(p["sid"]))
                if not info or not info.get("thread_id"):
                    print(f"SKIP {p['key']}: sem thread no destino", flush=True)
                    continue
                p["thread_id"] = info["thread_id"]

                max_bytes = p.get("max_bytes", 0)
                try:
                    shm_free = shutil.disk_usage(paths.TMP_RAM).free
                except OSError:
                    shm_free = 0
                use_ram, insufficient = choose_tmp(
                    tmp_mode, max_bytes, shm_free, mem_available()
                )
                p["tmp"] = "ram" if use_ram else "disk"
                if insufficient:
                    message = (
                        f"sid={p['sid']} part={p['part']}: tmpfs insuficiente "
                        f"(precisa {max_bytes + TMP_MARGIN}, livre {shm_free})"
                    )
                    if args.dry_run:
                        print(f"dry-run: {message}", flush=True)
                        return 1
                    state = load_state(paths.STATE)
                    state[p["key"]] = {
                        "status": "failed",
                        "exit": 126,
                        "errors": 0,
                        "timeout": False,
                        "error": "tmpfs_insuficiente",
                        "attempts": p["attempts"] + 1,
                        "sid": p["sid"],
                        "part": p["part"],
                        "thread_id": p["thread_id"],
                        "count": p["count"],
                        "bytes": p["bytes"],
                        "tmp": p["tmp"],
                        "seconds": 0,
                        "ts": int(time.time()),
                    }
                    save_state(paths.STATE, state)
                    print(f"SKIP {message}", flush=True)
                    continue
                tmpdir = paths.TMP_RAM if use_ram else paths.TMP_DISK
                env = dict(os.environ, TMPDIR=tmpdir)
                log_path = os.path.join(paths.LOG_DIR, f"{p['sid']}-{p['part']}.log")

                t0 = time.time()
                rc, timed_out = forward(
                    paths.part_path(p["sid"], p["name"]),
                    dest,
                    p["thread_id"],
                    env,
                    PART_TIMEOUT,
                    log_path,
                    dry_run=args.dry_run,
                )
                elapsed = time.time() - t0

                if args.dry_run:
                    print(
                        f"dry-run: sid={p['sid']} part={p['part']} tmp={p['tmp']}",
                        flush=True,
                    )
                    print("dry-run concluído; nenhum estado gravado", flush=True)
                    return 0

                errors = 0
                try:
                    with open(log_path, encoding="utf-8", errors="replace") as log:
                        text = log.read()
                    errors = text.count("ERROR") + text.count("error")
                except OSError:
                    pass

                state = load_state(paths.STATE)
                state[p["key"]] = {
                    "status": "done" if rc == 0 else "failed",
                    "exit": rc,
                    "errors": errors,
                    "timeout": timed_out,
                    "attempts": p["attempts"] + 1,
                    "sid": p["sid"],
                    "part": p["part"],
                    "thread_id": p["thread_id"],
                    "count": p["count"],
                    "bytes": p["bytes"],
                    "tmp": p["tmp"],
                    "seconds": round(elapsed, 1),
                    "ts": int(time.time()),
                }
                save_state(paths.STATE, state)
                if STOP:
                    print("parada solicitada; encerrando após o bloco", flush=True)
                    break

                done_bytes += p["bytes"]
                rate = (
                    done_bytes / (time.time() - started) if time.time() > started else 0
                )
                remaining = total_bytes - done_bytes
                eta_h = remaining / rate / 3600 if rate else 0
                print(
                    f"{n}/{len(queue)} sid={p['sid']} part={p['part']} "
                    f"msgs={p['count']} {p['bytes'] / 1024**2:.0f}MiB "
                    f"tmp={p['tmp']} exit={rc} err={errors} "
                    f"{'timeout ' if timed_out else ''}{elapsed:.0f}s | "
                    f"{done_bytes / 1024**3:.1f}GiB ETA {eta_h:.0f}h",
                    flush=True,
                )

            if STOP:
                break
            if args.once:
                print("pass único concluído; encerrando", flush=True)
                break

            state = load_state(paths.STATE)
            pending = len(
                build_queue(parts, load_json(paths.TOPICS), state, topic_bytes)
            )
            if pending:
                print(
                    f"sobrou {pending} parte(s); nova tentativa em {RETRY_SLEEP}s",
                    flush=True,
                )
                time.sleep(RETRY_SLEEP)

    return 0
