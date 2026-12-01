#!/usr/bin/env python3
import atexit
import argparse
import fcntl
import json
import os
import shutil
import signal
import subprocess
import sys
import time

HOME = os.path.expanduser("~")
BASE = os.environ.get("TGCLONE_DIR") or os.path.join(HOME, "Projects", "tg-clone")
from config import DEST_ID, require

DEST = str(require("TGCLONE_DEST_ID", DEST_ID))
STATE_PATH = os.path.join(BASE, "forward-state.json")
PID_PATH = os.path.join(BASE, "worker.pid")
LOCK_PATH = os.path.join(BASE, "worker.lock")
LOG_DIR = os.path.join(BASE, "forward-logs")
MAX_ATTEMPTS = int(os.environ.get("TGCLONE_MAX_ATTEMPTS", 10))
RETRY_SLEEP = int(os.environ.get("TGCLONE_RETRY_SLEEP", 300))
PART_TIMEOUT = int(os.environ.get("TGCLONE_PART_TIMEOUT", 3 * 3600))
STOP = False


def _lock_instance():
    fp = open(LOCK_PATH, "w", encoding="utf-8")
    try:
        fcntl.flock(fp, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print("erro: outro worker já está rodando (worker.lock)", flush=True)
        sys.exit(75)
    return fp


_LOCK_FP = _lock_instance()


def _on_stop(_signum, _frame):
    global STOP
    STOP = True


signal.signal(signal.SIGTERM, _on_stop)
signal.signal(signal.SIGINT, _on_stop)

_parser = argparse.ArgumentParser()
_parser.add_argument("--dry-run", action="store_true")
_parser.add_argument("--once", action="store_true")
ARGS = _parser.parse_args()

os.makedirs(LOG_DIR, exist_ok=True)

with open(PID_PATH, "w", encoding="utf-8") as f:
    f.write(str(os.getpid()))

TMP_DISK = os.environ.get("TGCLONE_TMP_DISK") or os.path.join(BASE, "tmp")
TMP_RAM = os.environ.get("TGCLONE_TMP_RAM") or "/dev/shm/tgclone"
RAM_LIMIT = 100 << 20
MEM_RESERVE = 1536 << 20


def clean_tmp():
    for d in (TMP_DISK, TMP_RAM):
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


def mem_available():
    try:
        with open("/proc/meminfo", encoding="utf-8") as f:
            for line in f:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) * 1024
    except OSError:
        pass
    return 0


clean_tmp()


def _remove_pid():
    try:
        os.remove(PID_PATH)
    except OSError:
        pass


atexit.register(_remove_pid)


with open(os.path.join(BASE, "parts2-manifest.json"), encoding="utf-8") as f:
    PARTS = json.load(f)

PAUSE_FILE = os.path.join(BASE, "pause")
PAUSED_FILE = os.path.join(BASE, "paused")


def load_topics():
    with open(os.path.join(BASE, "dest-topics.json"), encoding="utf-8") as f:
        return json.load(f)


def wait_if_paused():
    if STOP:
        return False
    if not os.path.exists(PAUSE_FILE):
        return True
    with open(PAUSED_FILE, "w", encoding="utf-8") as f:
        f.write(str(os.getpid()))
    while os.path.exists(PAUSE_FILE) and not STOP:
        time.sleep(2)
    try:
        os.remove(PAUSED_FILE)
    except OSError:
        pass
    return not STOP


topic_bytes = {}
for p in PARTS:
    topic_bytes[p["sid"]] = topic_bytes.get(p["sid"], 0) + p["bytes"]


def load_state():
    if not os.path.exists(STATE_PATH):
        return {}
    with open(STATE_PATH, encoding="utf-8") as f:
        return json.load(f)


def save_state(state):
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, STATE_PATH)


def build_queue(state):
    queue = []
    topics = load_topics()
    for p in PARTS:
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


pass_no = 0
while True:
    if not wait_if_paused():
        print("parada solicitada; encerrando", flush=True)
        break
    pass_no += 1
    state = load_state()
    queue = build_queue(state)
    if not queue:
        print("nada pendente; encerrando", flush=True)
        break

    total_bytes = sum(p["bytes"] for p in queue)
    print(
        f"pass={pass_no} fila={len(queue)} partes, {total_bytes / 1024**4:.2f} TiB",
        flush=True,
    )

    started = time.time()
    done_bytes = 0

    for n, p in enumerate(queue, start=1):
        if not wait_if_paused():
            break
        info = load_topics().get(str(p["sid"]))
        if not info or not info.get("thread_id"):
            print(f"SKIP {p['key']}: sem thread no destino", flush=True)
            continue
        p["thread_id"] = info["thread_id"]
        to = f'{{Peer:"{DEST}",Thread:{p["thread_id"]}}}'
        max_bytes = p.get("max_bytes", 0)
        try:
            shm_free = shutil.disk_usage(TMP_RAM).free
        except OSError:
            shm_free = 0
        use_ram = (
            max_bytes <= RAM_LIMIT
            and mem_available() >= MEM_RESERVE
            and shm_free >= max_bytes + (32 << 20)
        )
        tmpdir = TMP_RAM if use_ram else TMP_DISK
        env = dict(os.environ, TMPDIR=tmpdir)
        p["tmp"] = "ram" if use_ram else "disk"
        cmd = [
            "tdl",
            "forward",
            "--from",
            p["path"],
            "--to",
            to,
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
        log_path = os.path.join(LOG_DIR, f"{p['sid']}-{p['part']}.log")
        if ARGS.dry_run:
            cmd.append("--dry-run")
            print(
                f"dry-run: sid={p['sid']} part={p['part']} tmp={p['tmp']}", flush=True
            )
            subprocess.run(cmd, env=env)
            print("dry-run concluído; nenhum estado gravado", flush=True)
            sys.exit(0)

        t0 = time.time()
        timed_out = False
        try:
            with open(log_path, "w", encoding="utf-8") as log:
                proc = subprocess.run(
                    cmd,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    env=env,
                    timeout=PART_TIMEOUT,
                )
            rc = proc.returncode
        except subprocess.TimeoutExpired:
            rc = 124
            timed_out = True
        elapsed = time.time() - t0

        with open(log_path, encoding="utf-8", errors="replace") as log:
            text = log.read()
        errors = text.count("ERROR") + text.count("error")

        state = load_state()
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
        save_state(state)
        if STOP:
            print("parada solicitada; encerrando após o bloco", flush=True)
            break

        done_bytes += p["bytes"]
        rate = done_bytes / (time.time() - started) if time.time() > started else 0
        remaining = total_bytes - done_bytes
        eta_h = remaining / rate / 3600 if rate else 0

        print(
            f"{n}/{len(queue)} sid={p['sid']} part={p['part']} msgs={p['count']} "
            f"{p['bytes'] / 1024**2:.0f}MiB tmp={p['tmp']} exit={rc} err={errors} "
            f"{'timeout ' if timed_out else ''}{elapsed:.0f}s | "
            f"{done_bytes / 1024**3:.1f}GiB ETA {eta_h:.0f}h",
            flush=True,
        )

    if STOP:
        break

    if ARGS.once:
        print("pass único concluído; encerrando", flush=True)
        break

    state = load_state()
    pending = len(build_queue(state))
    if pending:
        print(
            f"sobrou {pending} parte(s); nova tentativa em {RETRY_SLEEP}s", flush=True
        )
        time.sleep(RETRY_SLEEP)
