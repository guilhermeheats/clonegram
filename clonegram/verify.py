import json
import os

from . import config, pairing, paths, signatures
from .state import load as load_state
from .telegram import tdl


def _load(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except json.JSONDecodeError as exc:
        raise SystemExit(f"erro: JSON inválido em {path}: {exc}") from exc


def _raw_chat():
    raw = config.raw_chat_id() or abs(config.chat_id())
    if not raw:
        raise SystemExit("erro: CLONEGRAM_RAW_CHAT_ID/CLONEGRAM_CHAT_ID vazios")
    return raw


def collect(sid):
    config.load_env_file()
    if not os.path.exists(paths.SIGS):
        if not os.path.exists(paths.RAW):
            raise SystemExit(f"erro: {paths.RAW} ausente; rode o export")
        signatures.build(paths.RAW, paths.SIGS)

    sigs = _load(paths.SIGS)
    parts = _load(paths.MANIFEST)
    state = load_state(paths.STATE)
    topics = _load(paths.TOPICS)
    info = topics.get(str(sid))
    if not info or not info.get("thread_id"):
        raise SystemExit(f"erro: sid {sid} sem thread no destino")
    thread = info["thread_id"]

    done = {k for k, v in state.items() if v.get("status") == "done"}
    expected = []
    pending = 0
    unknown = 0
    for p in parts:
        if p["sid"] != sid:
            continue
        if f"{sid}:{p['name']}" not in done:
            pending += 1
            continue
        for m in _load(paths.part_path(p["sid"], p["name"]))["messages"]:
            s = sigs.get(str(m["id"]))
            if s is None:
                unknown += 1
                continue
            expected.append((tuple(s), m["id"]))

    if pending:
        return {
            "sid": sid,
            "thread": thread,
            "pending": pending,
            "expected": expected,
            "unknown": unknown,
        }

    tmp = os.path.join(paths.BASE, "tmp", f"verify-{sid}.json")
    os.makedirs(os.path.dirname(tmp), exist_ok=True)
    proc = tdl.export_topic(_raw_chat(), thread, tmp)
    if proc.returncode != 0:
        raise SystemExit(f"erro: export do destino falhou: {proc.stderr[-200:]}")
    dest = _load(tmp)
    os.remove(tmp)

    found = [
        (signatures.signature(m.get("raw") or {}), m["id"])
        for m in dest.get("messages", [])
    ]
    missing, extra = pairing.pair(expected, found)
    return {
        "sid": sid,
        "thread": thread,
        "pending": 0,
        "expected": expected,
        "found": found,
        "missing": missing,
        "extra": extra,
        "unknown": unknown,
    }


def report(data):
    if data["pending"]:
        print(f"blocos_pendentes={data['pending']}")
        print("integro=nao_concluido")
        return 3
    missing = data["missing"]
    extra = data["extra"]
    print(
        f"esperado={len(data['expected'])} encontrado={len(data['found'])} "
        f"faltando={len(missing)} extra={len(extra)}"
    )
    if data.get("unknown"):
        print(f"ids sem assinatura={data['unknown']}")
    exp_map = {mid: sig for sig, mid in data["expected"]}
    for mid in missing[:5]:
        text, name, size = exp_map[mid]
        print(f"  faltando: id={mid} {name or '(sem arquivo)'} {size}B | {text[:50]!r}")
    found_map = {did: sig for sig, did in data["found"]}
    for did in extra[:5]:
        text, name, size = found_map[did]
        print(f"  extra: id={did} {name or '(sem arquivo)'} {size}B | {text[:50]!r}")
    if not missing and not extra:
        print("integro=sim")
        return 0
    print("integro=nao")
    return 2


def run(sid):
    try:
        data = collect(sid)
    except SystemExit as exc:
        print(exc)
        return 1
    return report(data)
