import argparse
import atexit
import json
import math
import os
import shutil
import signal
import time
from collections import deque

from . import config, paths, service, sizes, tuning
from .lock import WorkerLock
from .state import load as load_state
from .state import save as save_state
from .state import stamp as file_stamp
from .telegram.tdl import auth_error_line, forward


def _env_int(name, default):
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


def _env_float(name, default):
    try:
        value = float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default
    if not math.isfinite(value) or value < 0:
        return default
    return value


def _env_size(name, default):
    raw = os.environ.get(name)
    if raw is None or str(raw).strip() == "":
        return default
    try:
        return sizes.parse_size(raw)
    except (ValueError, OverflowError):
        return default


STOP = False
MAX_ATTEMPTS = _env_int("CLONEGRAM_MAX_ATTEMPTS", 10)
RETRY_SLEEP = _env_int("CLONEGRAM_RETRY_SLEEP", 300)
STOP_GRACE = _env_float("CLONEGRAM_STOP_GRACE", 15.0)
RAM_LIMIT = _env_size("CLONEGRAM_TMP_RAM_MAX", 1 << 30)
MEM_RESERVE = 1536 << 20
TMP_MARGIN = 32 << 20


def choose_tmp(
    mode,
    max_bytes,
    shm_free,
    mem_available,
    block_bytes=None,
    ram_limit=None,
):
    """Decide entre RAM e disco e sinaliza tmpfs insuficiente.

    Retorna (use_ram, insufficient).
    """
    mode = (mode or "auto").lower()
    if mode == "disk":
        return False, False
    if mode in ("tmpfs", "ram"):
        required = max(max_bytes, block_bytes or 0)
        return True, shm_free < required + TMP_MARGIN
    limit = RAM_LIMIT if ram_limit is None else ram_limit
    use = (
        max_bytes <= limit
        and mem_available >= max_bytes + MEM_RESERVE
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
        try:
            names = os.listdir(d)
        except OSError:
            continue
        for name in names:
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


def sleep_interruptible(seconds):
    deadline = time.monotonic() + max(0.0, seconds)
    while not STOP:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return True
        time.sleep(min(0.5, remaining))
    return False


def load_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except json.JSONDecodeError as exc:
        raise SystemExit(f"erro: JSON inválido em {path}: {exc}") from exc


def manifest_stamp(path=None):
    return file_stamp(path or paths.MANIFEST)


def load_manifest():
    while True:
        before = manifest_stamp()
        parts = load_json(paths.MANIFEST)
        after = manifest_stamp()
        if before is not None and before == after:
            break
    topic_bytes = {}
    for part in parts:
        topic_bytes[part["sid"]] = topic_bytes.get(part["sid"], 0) + part["bytes"]
    return parts, topic_bytes, after


def part_matches(rec, part):
    """True quando o estado done ainda corresponde ao bloco do manifesto."""
    if (
        rec.get("count") is not None
        and part.get("count") is not None
        and rec["count"] != part["count"]
    ):
        return False
    if rec.get("bytes") and part.get("bytes") and rec["bytes"] != part["bytes"]:
        return False
    rec_sha = rec.get("sha256")
    part_sha = part.get("sha256")
    if rec_sha and part_sha:
        return rec_sha == part_sha
    return True


def missing_sids(parts, topics):
    return sorted(
        {p["sid"] for p in parts if not topics.get(str(p["sid"]), {}).get("thread_id")}
    )


def build_queue(parts, topics, state, topic_bytes):
    queue = []
    for p in parts:
        info = topics.get(str(p["sid"]))
        if not info or not info.get("thread_id"):
            continue
        key = f"{p['sid']}:{p['name']}"
        rec = state.get(key, {})
        if rec.get("status") == "done" and part_matches(rec, p):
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


def exhausted_parts(parts, topics, state):
    keys = []
    for p in parts:
        info = topics.get(str(p["sid"]))
        if not info or not info.get("thread_id"):
            continue
        key = f"{p['sid']}:{p['name']}"
        rec = state.get(key, {})
        if rec.get("status") == "failed" and rec.get("attempts", 0) >= MAX_ATTEMPTS:
            keys.append(key)
    return sorted(keys)


def mark_idle(parts, topics, state, manifest):
    stamp_value = list(manifest) if manifest is not None else None
    exhausted = exhausted_parts(parts, topics, state)
    if exhausted:
        print(
            f"bloqueado: {len(exhausted)} parte(s) com tentativas esgotadas",
            flush=True,
        )
        save_state(
            paths.WORKER_STATE,
            {
                "state": "failed_exhausted",
                "manifest": stamp_value,
                "count": len(exhausted),
                "parts": exhausted[:20],
                "ts": int(time.time()),
            },
        )
        return
    print("nada pendente; clone concluído", flush=True)
    save_state(
        paths.WORKER_STATE,
        {
            "state": "complete",
            "manifest": stamp_value,
            "ts": int(time.time()),
        },
    )


def run(argv=None):
    parser = argparse.ArgumentParser(prog="clonegram worker")
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--tmp-mode", choices=["auto", "tmpfs", "disk"])
    args = parser.parse_args(argv)

    config.load_env_file()
    part_timeout = config.part_timeout()
    if args.tmp_mode:
        os.environ["CLONEGRAM_TMP_MODE"] = args.tmp_mode
    tmp_mode = os.environ.get("CLONEGRAM_TMP_MODE", "auto")

    options, problems = tuning.effective()
    for problem in problems:
        print(f"aviso: tuning: {problem}; mantido o default", flush=True)
    print(
        f"tdl: threads={options['threads']} pool={options['pool']} "
        f"limit={options['limit']} delay={options['delay']}",
        flush=True,
    )
    tune_label = tuning.label(options)

    dest = str(config.require("CLONEGRAM_DEST_ID", config.dest_id()))

    if not os.path.exists(paths.MANIFEST):
        print(f"erro: {paths.MANIFEST} ausente", flush=True)
        return 1

    with WorkerLock():
        pid_path = paths.PID
        with open(pid_path, "w", encoding="utf-8") as f:
            f.write(str(os.getpid()))

        def _remove_pid():
            try:
                os.remove(pid_path)
            except OSError:
                pass

        atexit.register(_remove_pid)
        signal.signal(signal.SIGTERM, _on_stop)
        signal.signal(signal.SIGINT, _on_stop)

        os.makedirs(paths.LOG_DIR, exist_ok=True)
        clean_tmp()

        try:
            parts, topic_bytes, current_manifest = load_manifest()
        except OSError as exc:
            print(f"erro: {exc}", flush=True)
            return 1
        if not args.dry_run:
            try:
                os.remove(paths.WORKER_STATE)
            except OSError:
                pass

        pass_no = 0
        missing = []
        while True:
            if not wait_if_paused():
                print("parada solicitada; encerrando", flush=True)
                break
            stamp = manifest_stamp()
            if stamp is None:
                print(f"erro: {paths.MANIFEST} ausente", flush=True)
                return 1
            if stamp != current_manifest:
                try:
                    parts, topic_bytes, current_manifest = load_manifest()
                except OSError as exc:
                    print(f"erro: {exc}", flush=True)
                    return 1
                print(
                    "manifesto recarregado; fila será recalculada",
                    flush=True,
                )
            pass_no += 1
            topics_data = load_json(paths.TOPICS)
            missing = missing_sids(parts, topics_data)
            if missing:
                print(
                    f"aviso: {len(missing)} tópico(s) sem thread no destino: "
                    f"{missing[:10]}",
                    flush=True,
                )
            state = load_state(paths.STATE)
            queue = build_queue(parts, topics_data, state, topic_bytes)
            if not queue:
                if missing:
                    print(
                        "erro: há partes sem thread; rode bootstrap/revise "
                        "dest-topics.json",
                        flush=True,
                    )
                    return 1
                mark_idle(parts, topics_data, state, current_manifest)
                break

            total_bytes = sum(p["bytes"] for p in queue)
            print(
                f"pass={pass_no} fila={len(queue)} partes, "
                f"{total_bytes / 1024**4:.2f} TiB",
                flush=True,
            )
            started = time.time()
            done_bytes = 0

            pending_queue = deque(queue)
            retries = []
            auth_blocked = False
            reload_manifest = False
            n = 0
            while pending_queue or retries:
                if not wait_if_paused():
                    break
                if manifest_stamp() != current_manifest:
                    print(
                        "manifesto alterado; recarregando fila",
                        flush=True,
                    )
                    reload_manifest = True
                    break
                now = time.time()
                retry_index = next(
                    (
                        index
                        for index, item in enumerate(retries)
                        if item["not_before"] <= now
                    ),
                    None,
                )
                if retry_index is not None:
                    p = retries.pop(retry_index)
                elif pending_queue:
                    p = pending_queue.popleft()
                else:
                    wait = min(item["not_before"] for item in retries) - now
                    if wait > 0 and not STOP:
                        sleep_interruptible(min(wait, 5))
                    continue
                n += 1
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
                    tmp_mode,
                    max_bytes,
                    shm_free,
                    mem_available(),
                    p.get("bytes", 0),
                )
                p["tmp"] = "ram" if use_ram else "disk"
                if insufficient:
                    required = max(max_bytes, p.get("bytes", 0)) + TMP_MARGIN
                    message = (
                        f"sid={p['sid']} part={p['part']}: tmpfs insuficiente "
                        f"(precisa {required}, livre {shm_free})"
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
                try:
                    rc, timed_out, cancelled = forward(
                        paths.part_path(p["sid"], p["name"]),
                        dest,
                        p["thread_id"],
                        env,
                        part_timeout,
                        log_path,
                        dry_run=args.dry_run,
                        options=options,
                        cancel=lambda: STOP,
                        cancel_grace=STOP_GRACE,
                    )
                except OSError as exc:
                    rc, timed_out, cancelled = 127, False, False
                    try:
                        os.makedirs(paths.LOG_DIR, exist_ok=True)
                        with open(log_path, "w", encoding="utf-8") as log:
                            log.write(f"tdl error: {exc}\n")
                    except OSError:
                        pass
                elapsed = time.time() - t0

                if args.dry_run:
                    if cancelled or (STOP and rc != 0):
                        print(
                            "parada solicitada; dry-run interrompido",
                            flush=True,
                        )
                        return 0
                    if timed_out:
                        print(f"dry-run: tdl timeout após {elapsed:.0f}s", flush=True)
                        return 124
                    if rc != 0:
                        print(f"dry-run: tdl falhou (exit={rc})", flush=True)
                        return rc
                    print(
                        f"dry-run: sid={p['sid']} part={p['part']} tmp={p['tmp']}",
                        flush=True,
                    )
                    print("dry-run concluído; nenhum estado gravado", flush=True)
                    return 0

                if cancelled or (STOP and rc != 0):
                    print(
                        "parada solicitada; bloco interrompido e será refeito",
                        flush=True,
                    )
                    clean_tmp()
                    break

                errors = 0
                text = ""
                try:
                    with open(log_path, encoding="utf-8", errors="replace") as log:
                        text = log.read()
                    errors = text.count("ERROR") + text.count("error")
                except OSError:
                    pass

                auth_line = auth_error_line(text) if rc != 0 else ""
                if auth_line:
                    print(
                        f"auth perdida: {auth_line[:200]}; pausando worker "
                        "(rode: tdl login && clonegram resume)",
                        flush=True,
                    )
                    service.request_pause()
                    auth_blocked = True
                    break

                state = load_state(paths.STATE)
                record = {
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
                    "tune": tune_label,
                    "seconds": round(elapsed, 1),
                    "ts": int(time.time()),
                }
                if p.get("sha256"):
                    record["sha256"] = p["sha256"]
                state[p["key"]] = record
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
                    f"tmp={p['tmp']} tune={tune_label} exit={rc} err={errors} "
                    f"{'timeout ' if timed_out else ''}{elapsed:.0f}s | "
                    f"{done_bytes / 1024**3:.1f}GiB ETA {eta_h:.0f}h",
                    flush=True,
                )

                if rc != 0:
                    attempts = p["attempts"] + 1
                    if attempts < MAX_ATTEMPTS:
                        retry_item = dict(p)
                        retry_item["attempts"] = attempts
                        retry_item["not_before"] = time.time() + RETRY_SLEEP
                        retries.append(retry_item)
                        print(
                            f"retry agendado: {p['key']} em {RETRY_SLEEP}s "
                            f"(tentativa {attempts + 1}/{MAX_ATTEMPTS})",
                            flush=True,
                        )
                    else:
                        print(
                            f"{p['key']}: tentativas esgotadas "
                            f"({attempts}/{MAX_ATTEMPTS})",
                            flush=True,
                        )

            if STOP:
                break
            if not (
                auth_blocked or reload_manifest or manifest_stamp() == current_manifest
            ):
                print(
                    "manifesto alterado; recarregando fila",
                    flush=True,
                )
                reload_manifest = True
            if reload_manifest:
                continue
            if auth_blocked:
                if args.once:
                    break
                continue
            state = load_state(paths.STATE)
            topics_data = load_json(paths.TOPICS)
            pending = len(build_queue(parts, topics_data, state, topic_bytes))
            if args.once:
                if not pending and not missing_sids(parts, topics_data):
                    mark_idle(parts, topics_data, state, current_manifest)
                print("pass único concluído; encerrando", flush=True)
                break
            if pending:
                print(
                    f"sobrou {pending} parte(s); nova tentativa em {RETRY_SLEEP}s",
                    flush=True,
                )
                if not sleep_interruptible(RETRY_SLEEP):
                    break

    return 1 if missing else 0
