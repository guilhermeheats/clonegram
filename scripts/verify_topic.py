#!/usr/bin/env python3
import json
import os
import sys

HOME = os.path.expanduser("~")
BASE = os.environ.get("TGCLONE_DIR") or os.path.join(HOME, "Projects", "tg-clone")

from pairing import pair
from signatures import build as build_signatures, signature

SIGS = os.path.join(BASE, "signatures.json")
RAW = os.path.join(BASE, "full-raw.json")

sid = int(sys.argv[1])
dest_path = sys.argv[2]

if not os.path.exists(SIGS):
    print("gerando assinaturas (uma vez)...", flush=True)
    build_signatures(RAW, SIGS)

with open(SIGS, encoding="utf-8") as f:
    sigs = json.load(f)

with open(os.path.join(BASE, "parts2-manifest.json"), encoding="utf-8") as f:
    parts = json.load(f)

state_path = os.path.join(BASE, "forward-state.json")
done = None
if os.path.exists(state_path):
    with open(state_path, encoding="utf-8") as f:
        state = json.load(f)
    done = {k for k, v in state.items() if v.get("status") == "done"}

expected = []
pending = 0
unknown = 0
for p in parts:
    if p["sid"] != sid:
        continue
    if done is not None and f"{sid}:{p['name']}" not in done:
        pending += 1
        continue
    with open(p["path"], encoding="utf-8") as f:
        for m in json.load(f)["messages"]:
            s = sigs.get(str(m["id"]))
            if s is None:
                unknown += 1
                continue
            expected.append((tuple(s), m["id"]))

if pending:
    print(f"blocos_pendentes={pending}")
    print("integro=nao_concluido")
    sys.exit(3)

with open(dest_path, encoding="utf-8") as f:
    dest = json.load(f)

found = [(signature(m.get("raw") or {}), m["id"]) for m in dest.get("messages", [])]
missing, extra = pair(expected, found)

print(
    f"esperado={len(expected)} encontrado={len(found)} "
    f"faltando={len(missing)} extra={len(extra)}"
)
if unknown:
    print(f"ids sem assinatura={unknown}")

exp_map = {mid: sig for sig, mid in expected}
for mid in missing[:5]:
    text, name, size = exp_map[mid]
    print(f"  faltando: id={mid} {name or '(sem arquivo)'} {size}B | {text[:50]!r}")

found_map = {did: sig for sig, did in found}
for did in extra[:5]:
    text, name, size = found_map[did]
    print(f"  extra: id={did} {name or '(sem arquivo)'} {size}B | {text[:50]!r}")

if not missing and not extra:
    print("integro=sim")
    sys.exit(0)
print("integro=nao")
sys.exit(2)
