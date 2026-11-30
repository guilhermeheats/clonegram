#!/usr/bin/env python3
import collections
import json
import os
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request

HOME = os.path.expanduser("~")
BASE = os.environ.get("TGCLONE_DIR") or os.path.join(HOME, "Projects", "tg-clone")
from config import SOURCE_ID, CHAT_ID as CFG_CHAT_ID, require

RAW_CHAT = str(require("TGCLONE_SOURCE_ID", SOURCE_ID))
CHAT_ID = str(require("TGCLONE_CHAT_ID", CFG_CHAT_ID))
SIGS = os.path.join(BASE, "signatures.json")
TOKEN_FILE = os.path.join(HOME, ".config/tgclone/bot.token")
LOG_DIR = os.path.join(BASE, "forward-logs")
CHUNK = 100


def load(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def doc_name(doc):
    name = doc.get("FileName") or ""
    if not name:
        for attr in doc.get("Attributes") or []:
            if attr.get("FileName"):
                name = attr["FileName"]
                break
    return name


def signature(raw):
    media = raw.get("Media") or {}
    if media.get("Photo"):
        return (raw.get("Message") or "", "", 0)
    doc = media.get("Document") or {}
    if doc:
        return (raw.get("Message") or "", doc_name(doc), doc.get("Size") or 0)
    return (raw.get("Message") or "", "", 0)


def api(token, method, params):
    data = urllib.parse.urlencode(params).encode()
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/{method}", data=data
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        try:
            return json.loads(e.read().decode())
        except Exception:
            return {"ok": False, "description": "http error"}


sid = int(sys.argv[1])
dest_path = sys.argv[2]
mode = sys.argv[3] if len(sys.argv) > 3 else "--analyze"

if not os.path.exists(SIGS):
    print("erro: signatures.json ausente; rode verify-topic antes")
    sys.exit(1)

sigs = load(SIGS)
parts = load(os.path.join(BASE, "parts2-manifest.json"))
topics = load(os.path.join(BASE, "dest-topics.json"))
info = topics.get(str(sid))
if not info or not info.get("thread_id"):
    print(f"erro: sid {sid} sem thread no destino")
    sys.exit(1)
thread = info["thread_id"]

state = (
    load(os.path.join(BASE, "forward-state.json"))
    if os.path.exists(os.path.join(BASE, "forward-state.json"))
    else {}
)
done = {k for k, v in state.items() if v.get("status") == "done"}

expected = []
pending = 0
for p in parts:
    if p["sid"] != sid:
        continue
    if f"{sid}:{p['name']}" not in done:
        pending += 1
        continue
    for m in load(p["path"])["messages"]:
        s = sigs.get(str(m["id"]))
        if s is not None:
            expected.append((tuple(s), m["id"]))

if pending:
    print(f"blocos_pendentes={pending}")
    sys.exit(3)

dest = load(dest_path)
found = [(signature(m.get("raw") or {}), m["id"]) for m in dest.get("messages", [])]

exp_by = collections.defaultdict(list)
for sig, mid in expected:
    exp_by[sig].append(mid)
found_by = collections.defaultdict(list)
for sig, did in found:
    found_by[sig].append(did)

missing = []
for sig, ids in exp_by.items():
    n = min(len(ids), len(found_by.get(sig, [])))
    missing.extend(ids[n:])

extra = []
for sig, dids in found_by.items():
    n = min(len(dids), len(exp_by.get(sig, [])))
    extra.extend(dids[n:])

missing.sort()
extra.sort()

print(
    f"esperado={len(expected)} encontrado={len(found)} faltando={len(missing)} extra={len(extra)}"
)

if mode == "--analyze":
    sys.exit(0 if not missing and not extra else 2)

if not missing and not extra:
    print("nada a fazer")
    sys.exit(0)

with open(TOKEN_FILE, encoding="utf-8") as f:
    token = f.read().strip()

if extra:
    deleted = 0
    for i in range(0, len(extra), CHUNK):
        chunk = extra[i : i + CHUNK]
        resp = api(
            token,
            "deleteMessages",
            {"chat_id": CHAT_ID, "message_ids": json.dumps(chunk)},
        )
        if resp.get("ok"):
            deleted += len(chunk)
        else:
            print(f"erro delete: {resp.get('description')}")
    print(f"apagadas={deleted}/{len(extra)}")

if missing:
    os.makedirs(os.path.join(BASE, "tmp"), exist_ok=True)
    sent = 0
    failed = 0
    for n, i in enumerate(range(0, len(missing), CHUNK), start=1):
        chunk = missing[i : i + CHUNK]
        path = os.path.join(BASE, "tmp", f"repair-{sid}-{n}.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(
                {
                    "id": int(RAW_CHAT),
                    "messages": [{"id": x, "type": "message"} for x in chunk],
                },
                f,
                separators=(",", ":"),
            )
        log_path = os.path.join(LOG_DIR, f"repair-{sid}-{n}.log")
        cmd = [
            "tdl",
            "forward",
            "--from",
            path,
            "--to",
            f'{{Peer:"{RAW_CHAT}",Thread:{thread}}}',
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
        with open(log_path, "w", encoding="utf-8") as log:
            rc = subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT).returncode
        if rc == 0:
            sent += len(chunk)
        else:
            failed += len(chunk)
        os.remove(path)
    print(f"reenviadas={sent}/{len(missing)} falhas={failed}")

print("reparo concluido")
