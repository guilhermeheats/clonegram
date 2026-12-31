import argparse
import ast
import fcntl
import json
import os
import re
import shutil
import statistics
import subprocess
import sys
import time
from datetime import datetime
from difflib import get_close_matches

from . import (
    __version__,
    alert,
    auth,
    backup,
    bootstrap,
    config,
    deep,
    deploy,
    install,
    logs,
    logview,
    paths,
    progress,
    repair,
    reset,
    retry,
    service,
    tuning,
    verify,
    worker,
    xdg_migrate,
)
from .state import is_done, valid_worker_state
from .state import load as load_state
from .state import stamp as state_stamp
from .telegram.bot import Bot

HOME = os.path.expanduser("~")
UNIT = os.environ.get("CLONEGRAM_UNIT", "clonegram.service")
SESSION = os.environ.get("CLONEGRAM_SESSION", "clonegram")
_STATUS_CACHE = {}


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


def _cached_json(path, default):
    current = state_stamp(path)
    if current is None:
        return _json(path, default)
    key = ("json", os.path.abspath(path))
    cached = _STATUS_CACHE.get(key)
    if cached and cached[0] == current and cached[1] is _json:
        return cached[2]
    data = _json(path, default)
    _STATUS_CACHE[key] = (current, _json, data)
    return data


def _cached_state(path):
    current = state_stamp(path)
    if current is None:
        return load_state(path)
    key = ("state", os.path.abspath(path))
    cached = _STATUS_CACHE.get(key)
    if cached and cached[0] == current and cached[1] is load_state:
        return cached[2]
    data = load_state(path)
    _STATUS_CACHE[key] = (current, load_state, data)
    return data


def _load_manifest(path):
    if not os.path.exists(path):
        return []
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except json.JSONDecodeError as exc:
        raise SystemExit(f"error: invalid JSON in {path}: {exc}") from exc
    except OSError as exc:
        raise SystemExit(f"error: could not read {path}: {exc}") from exc


def _cached_manifest(path):
    current = state_stamp(path)
    key = ("manifest", os.path.abspath(path))
    if current is None:
        _STATUS_CACHE.pop(key, None)
        return _load_manifest(path)
    cached = _STATUS_CACHE.get(key)
    if cached and cached[0] == current and cached[1] is _load_manifest:
        return cached[2]
    data = _load_manifest(path)
    _STATUS_CACHE[key] = (current, _load_manifest, data)
    return data


def _pid():
    return service.pid()


def _tail_line(path):
    try:
        lines = logview.tail_text(path, 4096).splitlines()
        return logview.clean_line(lines[-1]) if lines else ""
    except OSError:
        return ""


def _latest_log():
    return logview.find_log(paths.LOG, paths.LOG_DIR)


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


def _valid_manifest_part(part):
    if not isinstance(part, dict):
        return False
    sid = part.get("sid")
    if not isinstance(sid, (int, str)) or isinstance(sid, bool):
        return False
    name = part.get("name")
    if not isinstance(name, str) or not name:
        return False
    if not isinstance(part.get("bytes", 0), (int, float)):
        return False
    return True


def _valid_state_records(state):
    for rec in state.values():
        if not isinstance(rec, dict):
            return False
        for field in ("seconds", "bytes", "ts"):
            if field in rec and not isinstance(rec[field], (int, float)):
                return False
        if "tune" in rec and not isinstance(rec["tune"], str):
            return False
    return True


def collect_status():
    state_error = ""
    try:
        state = _cached_state(paths.STATE)
    except (SystemExit, OSError, ValueError) as exc:
        state = {}
        state_error = str(exc) or "invalid state"
        if state_error.startswith("error: "):
            state_error = state_error[len("error: ") :]
    if not isinstance(state, dict):
        state = {}
        if not state_error:
            state_error = "invalid state (expected object)"
    elif not all(isinstance(rec, dict) for rec in state.values()):
        state = {}
        if not state_error:
            state_error = "invalid state (records must be objects)"
    elif not _valid_state_records(state):
        state = {}
        if not state_error:
            state_error = "invalid state (fields with invalid type)"
    manifest_error = ""
    try:
        manifest = _cached_manifest(paths.MANIFEST)
    except (SystemExit, OSError, ValueError) as exc:
        manifest = []
        manifest_error = str(exc) or "invalid manifest"
        if manifest_error.startswith("error: "):
            manifest_error = manifest_error[len("error: ") :]
    if not isinstance(manifest, list):
        manifest = []
        if not manifest_error:
            manifest_error = "invalid manifest (expected list)"
    elif not all(_valid_manifest_part(part) for part in manifest):
        manifest = []
        if not manifest_error:
            manifest_error = "invalid manifest (items must have sid/name)"
    worker_state = valid_worker_state(
        _cached_json(paths.WORKER_STATE, {}),
        paths.MANIFEST,
    )

    total_parts = len(manifest)
    total_bytes = sum(p.get("bytes", 0) for p in manifest)
    manifest_by_key = {f"{p['sid']}:{p['name']}": p for p in manifest}
    done = [p for key, p in manifest_by_key.items() if is_done(state.get(key, {}), p)]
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
    block = None
    if sid is not None and part is not None:
        current_part = manifest_by_key.get(f"{sid}:{part:03d}.json")
        if current_part is None:
            current_part = next(
                (
                    candidate
                    for candidate in manifest
                    if candidate.get("sid") == sid and candidate.get("part") == part
                ),
                None,
            )
        total_items = (
            current_part.get("count") if isinstance(current_part, dict) else None
        )
        block = progress.read_block_progress(
            os.path.join(paths.LOG_DIR, f"{sid}-{part}.log"),
            total_items=total_items,
        )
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

    recent = [
        rec
        for rec in state.values()
        if rec.get("status") == "done" and (rec.get("seconds") or 0) > 0
    ]
    recent.sort(key=lambda rec: rec.get("ts", 0), reverse=True)
    recent = recent[:10]
    seconds = sum(rec["seconds"] for rec in recent)
    rate = sum(rec.get("bytes", 0) for rec in recent) / seconds if seconds else 0
    remaining = max(total_bytes - done_bytes, 0)
    eta_hours = remaining / rate / 3600 if rate else 0

    tune_values, _ = tuning.effective({**tuning.file_values(), **os.environ})
    tune_config = tuning.label(tune_values)
    latest = max(
        (rec for rec in state.values() if rec.get("tune")),
        key=lambda rec: rec.get("ts", 0),
        default=None,
    )
    tune_running = latest["tune"] if latest else ""
    tune_block = f"sid={latest.get('sid')} part={latest.get('part')}" if latest else ""

    result = {
        "version": __version__,
        "running": running,
        "paused": paused,
        "manager": manager,
        "pid": pid or "",
        "uptime": uptime,
        "sid": sid,
        "part": part,
        "tmp": tmp or "",
        "block_percent": block["percent"] if block else None,
        "block_overall_percent": block["overall_percent"] if block else None,
        "block_items_done": block["items_done"] if block else None,
        "block_items_total": block["items_total"] if block else None,
        "block_current_item": block["current_item"] if block else None,
        "block_eta": block["eta"] if block else "",
        "block_speed": block["speed"] if block else "",
        "block_bytes": block["bytes"] if block else "",
        "block_elapsed": block["elapsed"] if block else "",
        "done_parts": done_parts,
        "total_parts": total_parts,
        "done_bytes": done_bytes,
        "total_bytes": total_bytes,
        "percent": round(percent, 2),
        "failed_parts": failed,
        "worker_state": worker_state.get("state", ""),
        "last": last,
        "tune": tune_config,
        "tune_running": tune_running,
        "tune_block": tune_block,
        "rate_mbps": round(rate / 1024**2, 2),
        "eta_hours": round(eta_hours, 1),
        "boot": service.is_enabled_cached(),
        "linger": service.linger_enabled_cached(),
    }
    if state_error or manifest_error:
        result["error"] = "; ".join(
            error for error in (state_error, manifest_error) if error
        )
    return result


def cmd_status(args):
    st = collect_status()
    if args.json:
        print(json.dumps(st, ensure_ascii=False))
        if st.get("error"):
            return 1
    elif st.get("error"):
        print(f"error: {st['error']}", file=sys.stderr)
        return 1
    else:
        if st["running"]:
            extra = f", up {st['uptime']}" if st["uptime"] else ""
            state = "PAUSED" if st["paused"] else "RUNNING"
            print(f"worker:   {state} ({st['manager']}{extra})")
        else:
            print("worker:   STOPPED")
        if st["sid"] is not None:
            tmp = f" (temp: {st['tmp']})" if st["tmp"] else ""
            print(f"part:     sid {st['sid']} part {st['part']}{tmp}")
        if st.get("block_percent") is not None:
            overall = st.get("block_overall_percent")
            bar_pct = overall if overall is not None else st["block_percent"]
            line = f"block:    {progress.bar(bar_pct)} {bar_pct:5.1f}%"
            if st.get("block_current_item") and st.get("block_items_total"):
                line += f" · item {st['block_current_item']}/{st['block_items_total']}"
            if st.get("block_eta"):
                line += f" · ~{st['block_eta']}"
            if st.get("block_speed"):
                line += f" · {st['block_speed']}"
            print(line)
        print(
            f"progress: {st['done_parts']}/{st['total_parts']} parts "
            f"({st['percent']:.2f}%) | "
            f"{st['done_bytes'] / 1024**3:.2f} GiB / "
            f"{st['total_bytes'] / 1024**4:.2f} TiB"
        )
        print(f"failures: {st['failed_parts']} parts")
        if st.get("rate_mbps"):
            print(f"rate:     {st['rate_mbps']:.2f} MB/s | ETA {st['eta_hours']:.0f}h")
        boot = st.get("boot")
        if boot and boot != "unknown":
            print(f"boot:     {service.boot_label(boot)}")
        if st.get("tune"):
            origin = "env" if tuning.file_values() else "default"
            print(f"upload:   config {st['tune']} ({origin})")
            running = st.get("tune_running")
            if running and running != st["tune"]:
                print(
                    f"upload:   running {running} "
                    f"({st.get('tune_block', '')}) — pending restart"
                )
        if st["last"]:
            print(f"last:     {st['last']}")
        worker_state = st.get("worker_state", "")
        if worker_state == "complete":
            print("state:    complete (manifest finished)")
        elif worker_state == "failed_exhausted":
            print("state:    blocked (attempts exhausted)")
    return 0 if st["running"] else 1


def _tune_origin(key):
    if tuning.ENV[key] in tuning.file_values():
        return "file"
    if os.environ.get(tuning.ENV[key]):
        return "environment"
    return "default"


def _tune_apply_or_report(restart):
    if restart:
        result = service.request_restart()
        if result is None:
            print(
                "error: systemd unit missing; restart the worker manually",
                file=sys.stderr,
            )
            return 1
        if not result:
            print("error: could not schedule restart", file=sys.stderr)
            return 1
        print("restart scheduled; applies after the current block")
        return 0
    print("apply with: clonegram restart  (or use --restart)")
    return 0


def cmd_tune(args):
    config.load_env_file()
    restart = getattr(args, "restart", False)
    as_json = getattr(args, "json", False)

    if getattr(args, "reset", False):
        tuning.reset_file()
        for name in tuning.ENV.values():
            os.environ.pop(name, None)
        if as_json:
            data = {"values": tuning.DEFAULTS}
            if restart:
                data["restarted"] = bool(service.request_restart())
            print(json.dumps(data))
            return 0
        print("tuning removed; defaults: " + tuning.label(tuning.DEFAULTS))
        return _tune_apply_or_report(restart)

    changes = {
        "threads": getattr(args, "threads", None),
        "pool": getattr(args, "pool", None),
        "delay": getattr(args, "delay", None),
        "limit": getattr(args, "limit", None),
    }
    changes = {key: value for key, value in changes.items() if value is not None}

    if changes:
        values = tuning.effective()[0]
        values.update(changes)
        try:
            values = tuning.validate(values)
        except tuning.TuningError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        tuning.write_file(values)
        for key, value in values.items():
            os.environ[tuning.ENV[key]] = str(value)
        if as_json:
            data = {"values": values}
            if restart:
                data["restarted"] = bool(service.request_restart())
            print(json.dumps(data))
            return 0
        print("saved: " + tuning.label(values))
        return _tune_apply_or_report(restart)

    if restart:
        rc = _tune_apply_or_report(True)
        if rc:
            return rc

    values, problems = tuning.effective()
    if as_json:
        print(
            json.dumps(
                {
                    "values": values,
                    "defaults": tuning.DEFAULTS,
                    "limits": tuning.LIMITS,
                    "origins": {key: _tune_origin(key) for key in tuning.DEFAULTS},
                    "problems": problems,
                },
                ensure_ascii=False,
            )
        )
        return 0
    print("config: " + tuning.label(values))
    for key in tuning.DEFAULTS:
        low, high = tuning.LIMITS.get(key, (0, 0))
        limits = f"{low}..{high}" if key in tuning.LIMITS else "free"
        print(
            f"  {key:<8} {str(values[key]):<8} {_tune_origin(key):<9} "
            f"{limits:<8} {tuning.ENV[key]}"
        )
    for problem in problems:
        print(f"warning: {problem}")
    return 0


def _percentile(values, q):
    ordered = sorted(values)
    if not ordered:
        return 0.0
    index = min(len(ordered) - 1, max(0, int(round((len(ordered) - 1) * q))))
    return ordered[index]


def cmd_bench(args):
    config.load_env_file()
    state = load_state(paths.STATE)
    manifest = _json(paths.MANIFEST, [])
    if not isinstance(manifest, list):
        manifest = []

    records = []
    for key, rec in state.items():
        seconds = rec.get("seconds") or 0
        if rec.get("status") != "done" or seconds <= 0:
            continue
        records.append((rec.get("ts", 0), key, rec))
    records.sort(reverse=True)
    if getattr(args, "last", 0):
        records = records[: args.last]

    groups = {}
    for _, _key, rec in records:
        cfg = rec.get("tune") or "legacy"
        mbps = rec.get("bytes", 0) / 1024**2 / rec["seconds"]
        groups.setdefault(cfg, []).append((mbps, rec.get("bytes", 0)))

    total = sum(part.get("bytes", 0) for part in manifest)
    done_bytes = sum(
        part.get("bytes", 0)
        for part in manifest
        if is_done(state.get(f"{part['sid']}:{part['name']}", {}), part)
    )
    remaining = max(total - done_bytes, 0)

    legacy = (
        statistics.median([m for m, _ in groups["legacy"]])
        if groups.get("legacy")
        else 0
    )
    rows = []
    for cfg, items in groups.items():
        values = [mbps for mbps, _ in items]
        median = statistics.median(values)
        eta_hours = remaining / (median * 1024**2) / 3600 if median else 0
        rows.append(
            {
                "config": cfg,
                "n": len(values),
                "mbps": round(median, 2),
                "p10": round(_percentile(values, 0.1), 2),
                "p90": round(_percentile(values, 0.9), 2),
                "gib": round(sum(bytes_ for _, bytes_ in items) / 1024**3, 1),
                "eta_hours": round(eta_hours, 1),
                "delta_pct": (
                    round((median / legacy - 1) * 100, 1)
                    if legacy and cfg != "legacy"
                    else None
                ),
            }
        )
    rows.sort(key=lambda row: row["mbps"], reverse=True)

    if getattr(args, "json", False):
        print(json.dumps(rows, ensure_ascii=False))
        return 0
    if not rows:
        print("no completed blocks with recorded seconds")
        return 0

    header = (
        f"{'config':<16}{'n':>4}{'MB/s':>8}{'p10':>7}{'p90':>7}"
        f"{'GiB':>10}{'ETA':>9}{'vs legacy':>11}"
    )
    print(header)
    for row in rows:
        eta = (
            f"{row['eta_hours'] / 24:.1f}d"
            if row["eta_hours"] >= 48
            else f"{row['eta_hours']:.0f}h"
        )
        delta = "—" if row["delta_pct"] is None else f"{row['delta_pct']:+.0f}%"
        print(
            f"{row['config']:<16}{row['n']:>4}{row['mbps']:>8.2f}"
            f"{row['p10']:>7.2f}{row['p90']:>7.2f}{row['gib']:>10.1f}"
            f"{eta:>9}{delta:>11}"
        )
    return 0


def cmd_pause(args):
    if getattr(args, "wait", False):
        try:
            paused = service.pause_and_wait()
        except TimeoutError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        if paused:
            print("worker paused")
        else:
            print("worker is not running")
        return 0
    service.request_pause()
    print("pause requested; the worker will stop after the current block")
    return 0


def cmd_resume(_args):
    service.resume()
    print("resumed")
    return 0


def cmd_help(args):
    target = list(getattr(args, "command", []) or [])
    parser = build_parser()
    if not target:
        parser.print_help()
        return 0
    current = parser
    for index, token in enumerate(target):
        sub_action = next(
            (
                action
                for action in current._actions
                if isinstance(action, argparse._SubParsersAction)
            ),
            None,
        )
        if sub_action is None:
            current.error(f"unrecognized arguments: {' '.join(target[index:])}")
        if token not in sub_action.choices:
            choices = ", ".join(repr(choice) for choice in sub_action.choices)
            current.error(
                f"argument {sub_action.dest}: invalid choice: {token!r} "
                f"(choose from {choices})"
            )
        current = sub_action.choices[token]
    current.print_help()
    return 0


def cmd_login(args):
    return auth.login(
        getattr(args, "type", None),
        force=getattr(args, "force", False),
    )


def _with_pause(fn):
    paused = False
    was_paused = os.path.exists(paths.PAUSE) or os.path.exists(paths.PAUSED)
    try:
        paused = service.pause_and_wait()
        return fn()
    except TimeoutError as exc:
        print(f"error: {exc}", file=sys.stderr)
        if not was_paused:
            service.resume()
        return 1
    except KeyboardInterrupt:
        print("canceled", file=sys.stderr)
        if not paused and not was_paused:
            service.resume()
        return 130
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
    was_paused = os.path.exists(paths.PAUSE) or os.path.exists(paths.PAUSED)
    try:
        paused = service.pause_and_wait()
    except TimeoutError as exc:
        print(f"error: {exc}", file=sys.stderr)
        if not was_paused and not getattr(args, "no_restart", False):
            service.resume()
        return 1
    except KeyboardInterrupt:
        print("canceled", file=sys.stderr)
        if not was_paused and not getattr(args, "no_restart", False):
            service.resume()
        return 130
    try:
        return reset.run(args.sid, args.yes, getattr(args, "force", False))
    finally:
        if paused and not getattr(args, "no_restart", False):
            service.resume()


def cmd_retry(args):
    return retry.run(args.yes, args.dry_run)


def cmd_service(args):
    action = getattr(args, "action", "status") or "status"
    now = getattr(args, "now", False)
    if action == "status":
        if now:
            print("error: --now is only valid for on/off", file=sys.stderr)
            return 2
        state = service.service_state()
        print(f"unit:     {state['unit']}")
        print("installed: " + ("yes" if state["installed"] else "no"))
        if not state["installed"]:
            return 1
        print("active:    " + ("yes" if state["active"] else "no"))
        print(f"boot:     {service.boot_label(state['enabled'])}")
        linger = state["linger"]
        print("linger:   " + ("yes" if linger else "no" if linger is False else "?"))
        return 0
    if action == "on":
        return service.enable(now=now)
    if action == "off":
        return service.disable(now=now)
    print(f"error: invalid action: {action}", file=sys.stderr)
    return 2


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
    limit = getattr(args, "last", None)
    if limit is None:
        limit = getattr(args, "n", 20)
    if limit is None or limit < 1:
        print("error: number of lines must be >= 1", file=sys.stderr)
        return 2
    grep = getattr(args, "grep", None)
    errors = getattr(args, "errors", False)
    level = getattr(args, "level", None)
    if errors and level and level != "error":
        print("error: use --errors or --level, not both", file=sys.stderr)
        return 2
    if errors:
        level = "error"
    path = logview.find_log(paths.LOG, paths.LOG_DIR)
    if not path:
        print(f"error: {paths.LOG} missing", file=sys.stderr)
        return 1
    follow = getattr(args, "follow", False)
    if follow and logview.is_compressed(path):
        print(
            f"error: cannot follow compressed log {path}; omit -f to read it",
            file=sys.stderr,
        )
        return 1
    follower = logview.LogFollower(path) if follow else None
    try:
        try:
            max_bytes = follower.offset if follower else None
            lines = logview.read_lines(
                path, limit=limit, grep=grep, level=level, max_bytes=max_bytes
            )
        except OSError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        for line in lines:
            print(line)
        if not follow:
            return 0
        sys.stdout.flush()
        while True:
            for line in follower.poll():
                if logview.matches(line, grep=grep, level=level):
                    print(line, flush=True)
            time.sleep(logview.FOLLOW_INTERVAL)
    except KeyboardInterrupt:
        return 0
    finally:
        if follower is not None:
            follower.close()


def cmd_tui(_args):
    from . import tui

    return tui.run()


def cmd_prune_logs(args):
    install = getattr(args, "install", False)
    uninstall = getattr(args, "uninstall", False)
    if install and uninstall:
        print("error: use --install or --uninstall, not both", file=sys.stderr)
        return 2
    if getattr(args, "dry_run", False) and (install or uninstall):
        print(
            "error: --dry-run cannot be combined with --install/--uninstall",
            file=sys.stderr,
        )
        return 2
    compress_after_days = getattr(args, "compress_after_days", None)
    max_bytes = getattr(args, "max_bytes", None)
    if (install or uninstall) and (
        compress_after_days is not None or max_bytes is not None
    ):
        print(
            "error: --compress-after-days/--max-bytes cannot be combined with "
            "--install/--uninstall",
            file=sys.stderr,
        )
        return 2
    if install:
        return logs.install_timer(args.days)
    if uninstall:
        return logs.uninstall_timer()
    return logs.prune(
        args.days,
        args.yes,
        args.dry_run,
        compress_after_days=compress_after_days,
        max_bytes=max_bytes,
    )


def cmd_alert_check(args):
    return alert.check(dry_run=getattr(args, "dry_run", False))


def cmd_alert_test(_args):
    return alert.test()


def cmd_alert_status(_args):
    return alert.status()


def cmd_alert_setup(args):
    return alert.setup(forum=getattr(args, "forum", False))


def cmd_alert_install(_args):
    return alert.install()


def cmd_alert_uninstall(_args):
    return alert.uninstall()


def cmd_backup_setup(args):
    if args.enable and args.disable:
        print("error: use --enable or --disable, not both", file=sys.stderr)
        return 2
    if args.keep is not None and args.keep < 1:
        print("error: --keep must be >= 1", file=sys.stderr)
        return 2
    if getattr(args, "include_raw", False) and getattr(args, "no_include_raw", False):
        print(
            "error: use --include-raw or --no-include-raw, not both",
            file=sys.stderr,
        )
        return 2
    if getattr(args, "include_raw", False):
        include_raw = True
    elif getattr(args, "no_include_raw", False):
        include_raw = False
    else:
        include_raw = None
    enabled = True if args.enable else False if args.disable else None
    return backup.setup(
        dir=args.dir,
        enabled=enabled,
        keep=args.keep,
        include_raw=include_raw,
    )


def cmd_backup_run(args):
    return backup.run(
        dry_run=args.dry_run,
        scheduled=getattr(args, "scheduled", False),
    )


def cmd_backup_status(_args):
    return backup.status()


def cmd_backup_list(_args):
    items = backup.list_backups()
    if not items:
        print("no backups")
        return 0
    for item in items:
        stamp = datetime.fromtimestamp(item["mtime"]).strftime("%Y-%m-%d %H:%M")
        sha = "sha" if item["sha"] else "no-sha"
        print(f"{item['name']}  {item['size'] / 1024**2:7.1f} MiB  {stamp}  {sha}")
    return 0


def cmd_backup_enable(_args):
    return backup.set_enabled(True)


def cmd_backup_disable(_args):
    return backup.set_enabled(False)


def cmd_backup_verify(args):
    return backup.verify(name=getattr(args, "name", None))


def cmd_backup_install(_args):
    return backup.set_enabled(True)


def cmd_backup_uninstall(_args):
    return backup.set_enabled(False)


def cmd_install(args):
    return install.run(
        args.start,
        args.force,
        args.dry_run,
        args.unit_name,
        args.tmp_mode,
        alerts=not getattr(args, "no_alerts", False),
    )


def cmd_migrate_xdg(args):
    return xdg_migrate.run(
        dry_run=getattr(args, "dry_run", False),
        assume_yes=getattr(args, "yes", False),
        keep_legacy=getattr(args, "keep_legacy", False),
    )


def cmd_bootstrap(args):
    size = getattr(args, "size", None)
    if size is not None and (args.block_gb is not None or args.block_mb is not None):
        print("error: use --size or --block-gb/--block-mb, not both", file=sys.stderr)
        return 2
    if getattr(args, "dry_run", False):
        return bootstrap.dry_run(
            size=size,
            split=args.split,
            block_gb=args.block_gb,
            block_mb=args.block_mb,
            as_json=getattr(args, "json", False),
            content_aware=getattr(args, "content_aware", False),
        )
    return _with_pause(
        lambda: bootstrap.run(
            args.force,
            args.skip_export,
            args.split,
            args.block_gb,
            args.block_mb,
            size=size,
            yes=getattr(args, "yes", False),
            content_aware=getattr(args, "content_aware", False),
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

    print("== dependencies ==")
    if shutil.which("tdl"):
        r = _run(["tdl", "version"])
        ok("tdl: " + (r.stdout.splitlines()[0] if r and r.stdout else "ok"))
    else:
        fail("tdl not found in PATH")
    if sys.version_info >= (3, 10):
        ok(f"python3: {sys.version.split()[0]}")
    else:
        fail("python3 < 3.10")
    for binary in ("jq", "curl"):
        if shutil.which(binary):
            ok(f"{binary} ok")
        else:
            warn(f"{binary} missing (optional)")

    print("== paths ==")
    source = paths.data_source()
    ok(f"data: {paths.BASE} ({source})")
    if paths.data_conflict():
        warn("legacy and XDG data directories exist; run clonegram migrate-xdg")
    elif source == "legacy":
        warn("using legacy data directory; run clonegram migrate-xdg --dry-run")
    ok(f"config: {paths.config_dir()}")
    if paths.config_conflict():
        warn("legacy and XDG config directories exist; run clonegram migrate-xdg")
    elif (
        paths.config_dir() == paths.legacy_config_dir()
        and paths.xdg_config_dir() != paths.legacy_config_dir()
    ):
        warn("using legacy config directory; run clonegram migrate-xdg --dry-run")

    print("== configuration ==")
    env_file = config.env_file_path()
    token_file = paths.bot_token()
    if os.path.exists(env_file):
        mode = oct(os.stat(env_file).st_mode & 0o777)[2:]
        ok(f"env mode {mode}") if mode == "600" else warn(f"env mode {mode}")
        if config.chat_id() and config.raw_chat_id():
            ok("destination ids configured")
        else:
            fail(f"CLONEGRAM_CHAT_ID/CLONEGRAM_RAW_CHAT_ID empty in {env_file}")
    else:
        fail(f"env missing: {env_file}")

    tune_values, tune_problems = tuning.effective(
        {**tuning.file_values(), **os.environ}
    )
    if tune_problems:
        for problem in tune_problems:
            warn(f"tuning: {problem}")
    else:
        ok(f"tuning: {tuning.label(tune_values)}")

    bot = None
    if os.path.exists(token_file) and os.path.getsize(token_file) > 0:
        mode = oct(os.stat(token_file).st_mode & 0o777)[2:]
        ok(f"token mode {mode}") if mode == "600" else warn(f"token mode {mode}")
        bot = Bot.from_file(token_file, config.chat_id())
    else:
        fail(f"bot token missing: {token_file}")

    if bot and config.chat_id():
        me = bot.get_me()
        if me.get("ok"):
            ok(f"bot: @{me['result'].get('username')}")
            chat = bot.get_chat()
            if chat.get("ok") and chat["result"].get("is_forum"):
                ok(f"destination: {chat['result'].get('title')} (forum)")
            else:
                fail("destination getChat failed or is not a forum")
            member = bot.get_member(me["result"]["id"])
            status = (member.get("result") or {}).get("status")
            if status == "creator":
                ok("bot is the destination creator")
            elif status == "administrator":
                result = member.get("result") or {}
                if result.get("can_manage_topics"):
                    ok("bot can manage topics")
                else:
                    fail("bot missing can_manage_topics")
                if result.get("can_delete_messages"):
                    ok("bot can delete messages")
                else:
                    warn("bot missing can_delete_messages")
            else:
                fail("bot is not a destination administrator")
        else:
            fail("getMe failed (invalid token?)")

    print("== data ==")
    for name, path in (
        ("parts2-manifest.json", paths.MANIFEST),
        ("dest-topics.json", paths.TOPICS),
        ("forward-state.json", paths.STATE),
        ("signatures.json", paths.SIGS),
    ):
        if not os.path.exists(path):
            warn(f"{name} missing")
        elif _valid_json(path):
            ok(name)
        else:
            fail(f"{name} invalid")
    if os.path.exists(paths.MANIFEST) and _valid_json(paths.MANIFEST):
        manifest = _json(paths.MANIFEST, [])
        if isinstance(manifest, list):
            semmax = sum(1 for p in manifest if p.get("max_bytes") is None)
            if semmax:
                warn("manifest without max_bytes; run bootstrap to regenerate")
            else:
                ok("max_bytes present")
    if os.path.exists(os.path.join(HOME, ".tdl", "data", "default")):
        ok("tdl session present")
    else:
        warn("tdl session missing (run tdl login -T qr)")

    print("== resources ==")
    try:
        free = shutil.disk_usage(paths.BASE).free // (1024**3)
        ok(f"disk: {free} GiB free") if free > 5 else warn(f"disk: {free} GiB")
    except OSError as exc:
        fail(f"disk: {exc}")
    try:
        shm = shutil.disk_usage("/dev/shm").free // (1024**2)
        ok(f"shm: {shm} MiB free") if shm > 200 else warn(f"shm: {shm} MiB")
    except OSError as exc:
        warn(f"shm: {exc}")
    try:
        with open("/proc/meminfo", encoding="utf-8") as f:
            mem = 0
            for line in f:
                if line.startswith("MemAvailable:"):
                    mem = int(line.split()[1]) // 1024
        ok(f"RAM: {mem} MiB available") if mem > 1536 else warn(f"RAM: {mem} MiB")
    except OSError:
        warn("could not read MemAvailable")

    print("== execution ==")
    enabled = _run(["systemctl", "--user", "is-enabled", UNIT])
    active = _run(["systemctl", "--user", "is-active", UNIT])
    linger = _run(
        ["loginctl", "show-user", os.environ.get("USER", ""), "-p", "Linger", "--value"]
    )
    ok("systemd enabled") if enabled and enabled.stdout.strip() == "enabled" else warn(
        "systemd not enabled"
    )
    ok(
        "worker active (systemd)"
    ) if active and active.stdout.strip() == "active" else warn("worker stopped")
    ok("linger enabled (boot)") if linger and linger.stdout.strip() == "yes" else warn(
        "linger disabled"
    )

    try:
        with open(paths.LOCK, "w", encoding="utf-8") as fh:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        ok("lock free")
    except OSError:
        ok("lock in use (worker active)")
    if _run(["pgrep", "-x", "tdl"]) and _run(["pgrep", "-x", "tdl"]).returncode == 0:
        warn("tdl is running; login not verified")

    print()
    if fails:
        print(f"result: {fails} failure(s), {warns} warning(s)")
        return 1
    print(f"result: ok ({warns} warning(s))")
    return 0


class _CloneGramHelpFormatter(argparse.RawDescriptionHelpFormatter):
    def _format_action(self, action):
        if isinstance(action, argparse._SubParsersAction):
            return self._join_parts(
                [
                    self._format_action(subaction)
                    for subaction in action._get_subactions()
                ]
            )
        return super()._format_action(action)


class _CloneGramArgumentParser(argparse.ArgumentParser):
    def error(self, message):
        sub_action = next(
            (
                action
                for action in self._actions
                if isinstance(action, argparse._SubParsersAction)
            ),
            None,
        )
        if sub_action is not None:
            prefix = f"argument {sub_action.dest}: invalid choice: "
            if message.startswith(prefix):
                raw = message[len(prefix) :].rsplit(" (choose from ", 1)[0]
                try:
                    token = ast.literal_eval(raw)
                except (SyntaxError, ValueError):
                    token = None
                if isinstance(token, str):
                    self._exit_invalid_command(token, list(sub_action.choices))
        super().error(message)

    def _exit_invalid_command(self, token, choices):
        similar = get_close_matches(token, choices, n=3, cutoff=0.6)
        message = (
            f"{self.prog}: {token!r} is not a {self.prog} command. "
            f"See '{self.prog} --help'."
        )
        if len(similar) == 1:
            message += f"\n\nThe most similar command is\n\t{similar[0]}"
        elif similar:
            message += "\n\nThe most similar commands are\n" + "\n".join(
                f"\t{name}" for name in similar
            )
        self.exit(1, message + "\n")


def _add_command(sub, name, summary, description=None, examples=None, usage=None):
    epilog = None
    if examples:
        epilog = "Examples:\n" + "\n".join(f"  {example}" for example in examples)
    return sub.add_parser(
        name,
        help=summary,
        description=description or summary,
        epilog=epilog,
        usage=usage,
        formatter_class=_CloneGramHelpFormatter,
    )


def _parse_size_arg(value):
    try:
        return logs.parse_size(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def build_parser():
    parser = _CloneGramArgumentParser(
        prog="clonegram",
        usage="%(prog)s [-h | --help] [-v | --version] <command> [<args>]",
        description=(
            "CloneGram: resumable Telegram channel/group clone tool powered by tdl."
        ),
        epilog=(
            "Examples:\n"
            "  clonegram status\n"
            "  clonegram bootstrap --dry-run --size 2GiB\n"
            "  clonegram login\n"
            "  clonegram tui\n\n"
            "Run 'clonegram help <command>' or 'clonegram <command> --help' "
            "for command details."
        ),
        formatter_class=_CloneGramHelpFormatter,
    )
    parser.add_argument(
        "-v",
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
        help="show program's version number and exit",
    )
    sub = parser.add_subparsers(
        dest="cmd", required=True, title="commands", prog=parser.prog
    )

    p = _add_command(
        sub,
        "help",
        "Show help for a command",
        description=(
            "Show root help or the help of a command. Equivalent to running "
            "'clonegram <command> --help'."
        ),
        examples=[
            "clonegram help",
            "clonegram help bootstrap",
            "clonegram help backup setup",
        ],
    )
    p.add_argument(
        "command",
        nargs="*",
        metavar="COMMAND",
        help="command path to show help for (default: root help)",
    )
    p.set_defaults(func=cmd_help)

    p = _add_command(
        sub,
        "status",
        "Show worker status and progress",
        examples=["clonegram status", "clonegram status --json"],
    )
    p.add_argument("--json", action="store_true", help="print status as JSON")
    p.set_defaults(func=cmd_status)

    p = _add_command(
        sub,
        "doctor",
        "Check dependencies, bot, disk, systemd and locks",
    )
    p.set_defaults(func=cmd_doctor)

    p = _add_command(
        sub,
        "worker",
        "Run the clone worker (normally started by systemd)",
    )
    p.add_argument(
        "--once",
        action="store_true",
        help="process one pass and exit",
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="simulate one block without writing state",
    )
    p.set_defaults(func=cmd_worker)

    p = _add_command(
        sub,
        "pause",
        "Request worker pause after the current block",
    )
    p.add_argument(
        "--wait",
        action="store_true",
        help="wait until the worker pauses (up to the configured timeout)",
    )
    p.set_defaults(func=cmd_pause)

    p = _add_command(sub, "resume", "Resume a paused worker")
    p.set_defaults(func=cmd_resume)

    p = _add_command(
        sub,
        "login",
        "Log in to tdl, validate the session and resume an auth pause",
        description=(
            "Interactive tdl login wrapper. Choose QR Code (default), phone "
            "code or desktop, validate the session with 'tdl chat ls' and "
            "resume the worker when paused by an auth loss."
        ),
        examples=["clonegram login", "clonegram login --type code"],
    )
    p.add_argument(
        "--type",
        choices=auth.LOGIN_TYPES,
        default=None,
        help="login method (default: interactive menu, QR Code)",
    )
    p.add_argument(
        "--force",
        action="store_true",
        help="allow login while the worker is running",
    )
    p.set_defaults(func=cmd_login)

    p = _add_command(sub, "start", "Start the systemd worker unit")
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="run a worker dry-run instead of starting the service",
    )
    p.set_defaults(func=cmd_start)

    p = _add_command(
        sub,
        "service",
        "Show or change systemd boot state",
        examples=[
            "clonegram service status",
            "clonegram service on --now",
            "clonegram service off --now",
        ],
    )
    p.add_argument(
        "action",
        nargs="?",
        choices=["status", "on", "off"],
        default="status",
        help="service action (status, on or off; default: status)",
    )
    p.add_argument(
        "--now",
        action="store_true",
        help="apply immediately (start or stop the service)",
    )
    p.set_defaults(func=cmd_service)

    p = _add_command(
        sub,
        "stop",
        "Stop the worker quickly (current block is retried later)",
    )
    p.set_defaults(func=cmd_stop)

    p = _add_command(sub, "restart", "Stop and start the worker")
    p.set_defaults(func=cmd_restart)

    p = _add_command(
        sub,
        "logs",
        "Show lines from forward-run.log",
        examples=[
            "clonegram logs 100",
            "clonegram logs --grep ERROR --last 50",
            "clonegram logs --errors -f",
        ],
    )
    p.add_argument(
        "n",
        nargs="?",
        type=int,
        default=20,
        help="number of lines (default: 20)",
    )
    p.add_argument(
        "--last",
        type=int,
        metavar="N",
        default=None,
        help="show the last N matching lines (overrides N)",
    )
    p.add_argument(
        "--grep",
        metavar="TEXT",
        default=None,
        help="show only lines containing TEXT (case-insensitive)",
    )
    p.add_argument(
        "--level",
        choices=("error", "warn", "info"),
        default=None,
        help="minimum level filter: error, warn or info",
    )
    p.add_argument(
        "--errors",
        action="store_true",
        help=(
            "show only error/auth/timeout/failed lines (same as --level error; "
            "not with another --level)"
        ),
    )
    p.add_argument(
        "-f",
        "--follow",
        action="store_true",
        help="follow new log lines (requires an uncompressed .log)",
    )
    p.set_defaults(func=cmd_logs)

    p = _add_command(
        sub,
        "prune-logs",
        "Prune old block logs",
        examples=[
            "clonegram prune-logs --dry-run",
            "clonegram prune-logs --days 3 -y",
            "clonegram prune-logs --install --days 3",
        ],
    )
    p.add_argument(
        "--days",
        type=int,
        default=logs.DEFAULT_DAYS,
        help="delete logs older than this many days (default: 3)",
    )
    p.add_argument(
        "--compress-after-days",
        type=int,
        default=None,
        help=(
            "compress logs older than this many days to .log.gz "
            "(default: 1; env: CLONEGRAM_LOGS_COMPRESS_AFTER_DAYS)"
        ),
    )
    p.add_argument(
        "--max-bytes",
        type=_parse_size_arg,
        default=None,
        help=(
            "total size limit for block logs, e.g. 512MiB or 1GiB; 0 disables "
            "(default: 512MiB; env: CLONEGRAM_LOGS_MAX_BYTES)"
        ),
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="list what would be compressed/removed",
    )
    p.add_argument(
        "-y",
        "--yes",
        action="store_true",
        help="confirm without prompting",
    )
    p.add_argument(
        "--install",
        action="store_true",
        help="install and enable the daily prune timer",
    )
    p.add_argument(
        "--uninstall",
        action="store_true",
        help="remove the prune timer",
    )
    p.set_defaults(func=cmd_prune_logs)

    p = _add_command(
        sub,
        "alert",
        "Telegram alert notifications",
        description="Evaluate alert rules and manage the alert timer.",
        examples=["clonegram alert check --dry-run", "clonegram alert setup"],
        usage="%(prog)s [-h | --help] <action> [<args>]",
    )
    ap = p.add_subparsers(
        dest="alert_action", required=True, title="actions", prog=p.prog
    )

    sp = _add_command(ap, "check", "Evaluate alert rules and send notifications")
    sp.add_argument(
        "--dry-run",
        action="store_true",
        help="print the alert message without sending",
    )
    sp.set_defaults(func=cmd_alert_check)

    sp = _add_command(ap, "test", "Send a test alert")
    sp.set_defaults(func=cmd_alert_test)

    sp = _add_command(ap, "status", "Show alert state and timer status")
    sp.set_defaults(func=cmd_alert_status)

    sp = _add_command(ap, "setup", "Configure the alert chat (DM or forum topic)")
    sp.add_argument(
        "--forum",
        action="store_true",
        help="create a forum topic in the destination group",
    )
    sp.set_defaults(func=cmd_alert_setup)

    sp = _add_command(ap, "install", "Install and enable the alert timer")
    sp.set_defaults(func=cmd_alert_install)

    sp = _add_command(ap, "uninstall", "Remove the alert timer")
    sp.set_defaults(func=cmd_alert_uninstall)

    p = _add_command(
        sub,
        "backup",
        "Backup configuration, archives and verification",
        description="Configure, create and verify CloneGram data backups.",
        examples=[
            "clonegram backup setup",
            "clonegram backup run --dry-run",
            "clonegram backup verify",
        ],
        usage="%(prog)s [-h | --help] <action> [<args>]",
    )
    bp = p.add_subparsers(
        dest="backup_action", required=True, title="actions", prog=p.prog
    )

    sp = _add_command(
        bp,
        "setup",
        "Configure backup destination and retention, and apply the timer",
    )
    sp.add_argument(
        "--dir",
        help=(
            "backup destination directory (default: $XDG_DATA_HOME/clonegram-backups)"
        ),
    )
    sp.add_argument(
        "--enable",
        action="store_true",
        help="enable automatic backups",
    )
    sp.add_argument(
        "--disable",
        action="store_true",
        help="disable automatic backups",
    )
    sp.add_argument(
        "--keep",
        type=int,
        help="number of backups to keep (default: 14)",
    )
    sp.add_argument(
        "--include-raw",
        action="store_true",
        help="include full-raw.json in archives",
    )
    sp.add_argument(
        "--no-include-raw",
        action="store_true",
        help="exclude full-raw.json from archives",
    )
    sp.set_defaults(func=cmd_backup_setup)

    sp = _add_command(bp, "run", "Create a backup archive")
    sp.add_argument(
        "--dry-run",
        action="store_true",
        help="show files that would be archived",
    )
    sp.add_argument(
        "--scheduled",
        action="store_true",
        help="run only if automatic backup is enabled",
    )
    sp.set_defaults(func=cmd_backup_run)

    sp = _add_command(bp, "status", "Show backup settings and last backup")
    sp.set_defaults(func=cmd_backup_status)

    sp = _add_command(bp, "list", "List available backups")
    sp.set_defaults(func=cmd_backup_list)

    sp = _add_command(
        bp,
        "verify",
        "Verify archive checksums and consistency",
    )
    sp.add_argument(
        "name",
        nargs="?",
        help="specific archive name (default: all backups)",
    )
    sp.set_defaults(func=cmd_backup_verify)

    sp = _add_command(bp, "enable", "Enable automatic backups and timer")
    sp.set_defaults(func=cmd_backup_enable)

    sp = _add_command(bp, "disable", "Disable automatic backups and timer")
    sp.set_defaults(func=cmd_backup_disable)

    sp = _add_command(
        bp,
        "install",
        "Install and enable the backup timer (alias of enable)",
    )
    sp.set_defaults(func=cmd_backup_install)

    sp = _add_command(
        bp,
        "uninstall",
        "Remove the backup timer (alias of disable)",
    )
    sp.set_defaults(func=cmd_backup_uninstall)

    p = _add_command(
        sub,
        "install",
        "Install env, token, local wrapper, systemd unit and linger",
        examples=["clonegram install --start", "clonegram install --dry-run"],
    )
    p.add_argument(
        "--start",
        action="store_true",
        help="start the worker after installation",
    )
    p.add_argument(
        "--force",
        action="store_true",
        help="recreate env and token files",
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="show what would be done without changing files",
    )
    p.add_argument(
        "--unit-name",
        default="clonegram.service",
        help="systemd unit name (default: clonegram.service)",
    )
    p.add_argument(
        "--tmp-mode",
        choices=["auto", "tmpfs", "disk"],
        default="auto",
        help="temporary storage mode for tdl downloads (default: auto)",
    )
    p.add_argument(
        "--no-alerts",
        action="store_true",
        help="skip alert timer installation",
    )
    p.set_defaults(func=cmd_install)

    p = _add_command(
        sub,
        "migrate-xdg",
        "Migrate legacy data/config paths to XDG directories",
        examples=[
            "clonegram migrate-xdg --dry-run",
            "clonegram migrate-xdg -y",
            "clonegram migrate-xdg -y --keep-legacy",
        ],
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="list what would be migrated without changing files",
    )
    p.add_argument(
        "-y",
        "--yes",
        action="store_true",
        help="confirm without prompting",
    )
    p.add_argument(
        "--keep-legacy",
        action="store_true",
        help="copy files to XDG and keep the legacy files",
    )
    p.set_defaults(func=cmd_migrate_xdg)

    p = _add_command(
        sub,
        "bootstrap",
        "Export source, build signatures/blocks and create destination topics",
        examples=[
            "clonegram bootstrap --dry-run --size 2GiB",
            "clonegram bootstrap --split --size 2GiB --content-aware",
            "clonegram bootstrap --no-split",
        ],
    )
    p.add_argument(
        "--force",
        action="store_true",
        help="re-export and rebuild all artifacts",
    )
    p.add_argument(
        "--skip-export",
        action="store_true",
        help="reuse existing full-raw.json",
    )
    p.add_argument(
        "--split",
        dest="split",
        action="store_true",
        help="split topics into size-limited blocks",
    )
    p.add_argument(
        "--no-split",
        dest="split",
        action="store_false",
        help="keep one block per topic",
    )
    p.set_defaults(split=None)
    p.add_argument(
        "--size",
        help="target block size (default: 2GiB; for example 2GiB or 512MiB)",
    )
    p.add_argument("--block-gb", type=int, help="legacy block size in GB")
    p.add_argument("--block-mb", type=int, help="legacy block size in MB")
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="preview block plan without changing files",
    )
    p.add_argument(
        "--json",
        action="store_true",
        help="print dry-run preview as JSON",
    )
    p.add_argument(
        "--content-aware",
        action="store_true",
        help="preserve completed blocks and repack only pending content",
    )
    p.add_argument(
        "-y",
        "--yes",
        action="store_true",
        help="confirm potentially destructive changes",
    )
    p.set_defaults(func=cmd_bootstrap)

    p = _add_command(
        sub,
        "deploy",
        "Deploy or configure a runtime (systemd, Docker, Podman or LXC)",
        examples=[
            "clonegram deploy --runtime systemd --tmp-mode auto -y",
            "clonegram deploy --runtime docker --dry-run",
        ],
    )
    p.add_argument(
        "--runtime",
        choices=[key for key, _ in deploy.RUNTIMES],
        help="runtime to deploy",
    )
    p.add_argument(
        "--tmp-mode",
        choices=[key for key, _ in deploy.MODES],
        help="temporary storage mode",
    )
    p.add_argument(
        "-y",
        "--yes",
        action="store_true",
        help="confirm deployment",
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="show what would be done without changing files",
    )
    p.set_defaults(func=cmd_deploy)

    p = _add_command(
        sub,
        "tune",
        "Show or change tdl upload tuning",
        examples=[
            "clonegram tune",
            "clonegram tune --threads 8 --pool 16 --limit 2 --restart",
            "clonegram tune --reset",
        ],
    )
    p.add_argument("--threads", type=int, help="tdl threads (1-16)")
    p.add_argument("--pool", type=int, help="tdl connection pool (1-64)")
    p.add_argument(
        "--delay",
        help="delay between tasks (for example 200ms, 1s or 0)",
    )
    p.add_argument("--limit", type=int, help="concurrent forward limit (1-8)")
    p.add_argument(
        "--reset",
        action="store_true",
        help="remove tuning overrides",
    )
    p.add_argument(
        "--restart",
        action="store_true",
        help="restart the worker to apply changes",
    )
    p.add_argument("--json", action="store_true", help="print values as JSON")
    p.set_defaults(func=cmd_tune)

    p = _add_command(
        sub,
        "bench",
        "Show throughput statistics from completed blocks",
        examples=["clonegram bench", "clonegram bench --json"],
    )
    p.add_argument(
        "--last",
        type=int,
        default=0,
        help="analyze only the N most recent blocks (0: all)",
    )
    p.add_argument(
        "--json",
        action="store_true",
        help="print statistics as JSON",
    )
    p.set_defaults(func=cmd_bench)

    p = _add_command(sub, "tui", "Open the interactive TUI")
    p.set_defaults(func=cmd_tui)

    p = _add_command(
        sub,
        "verify-topic",
        "Verify a destination topic against the source signatures",
    )
    p.add_argument("sid", type=int, help="source topic id")
    p.set_defaults(func=cmd_verify)

    p = _add_command(
        sub,
        "repair-topic",
        "Resend missing messages in a topic",
    )
    p.add_argument("sid", type=int, help="source topic id")
    p.add_argument(
        "-y",
        "--yes",
        action="store_true",
        help="confirm without prompting",
    )
    p.add_argument(
        "--force-extras",
        action="store_true",
        help="delete extra destination messages (dangerous)",
    )
    p.set_defaults(func=cmd_repair)

    p = _add_command(
        sub,
        "deep-verify",
        "Compare source and destination files by SHA-256",
    )
    p.add_argument("sid", type=int, help="source topic id")
    p.add_argument(
        "--max-mb",
        type=int,
        default=200,
        help="maximum file size to download in MiB (default: 200)",
    )
    p.add_argument(
        "--limit",
        type=int,
        default=5,
        help="number of files to verify (default: 5)",
    )
    p.add_argument(
        "--all",
        action="store_true",
        help="verify all files (ignores --limit)",
    )
    p.add_argument(
        "-y",
        "--yes",
        action="store_true",
        help="kept for compatibility; deep-verify does not prompt",
    )
    p.set_defaults(func=cmd_deep)

    p = _add_command(
        sub,
        "reset-topic",
        "Delete and recreate a destination topic, clearing its state",
    )
    p.add_argument("sid", type=int, help="source topic id")
    p.add_argument(
        "-y",
        "--yes",
        action="store_true",
        help="confirm without prompting",
    )
    p.add_argument(
        "--no-restart",
        action="store_true",
        help="do not resume the worker automatically",
    )
    p.add_argument(
        "--force",
        action="store_true",
        help="continue even if topic deletion fails",
    )
    p.set_defaults(func=cmd_reset)

    p = _add_command(
        sub,
        "retry",
        "Retry auth-failed blocks by resetting attempts",
        examples=[
            "clonegram retry --auth --dry-run",
            "clonegram retry --auth -y",
        ],
    )
    p.add_argument(
        "--auth",
        action="store_true",
        required=True,
        help="reset auth failures (required)",
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="list failures without changing state",
    )
    p.add_argument(
        "-y",
        "--yes",
        action="store_true",
        help="confirm without prompting",
    )
    p.set_defaults(func=cmd_retry)

    return parser


def main(argv=None):
    config.load_env_file()
    if argv is None:
        argv = sys.argv[1:]
    if not argv:
        if not sys.stdin.isatty():
            print(
                "usage: clonegram <command>; interactive mode requires a TTY",
                file=sys.stderr,
            )
            return 2
        return deploy.run()
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)
