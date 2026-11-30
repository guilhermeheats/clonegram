#!/usr/bin/env python3
import collections
import json
import os
import sys

HOME = os.path.expanduser("~")
BASE = os.environ.get("TGCLONE_DIR") or os.path.join(HOME, "Projects", "tg-clone")
SIGS = os.path.join(BASE, "signatures.json")
RAW = os.path.join(BASE, "full-raw.json")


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


def build_signatures():
    with open(RAW, encoding="utf-8") as f:
        data = f.read()
    start = data.index('"messages"')
    start = data.index("[", start) + 1
    dec = json.JSONDecoder()
    i = start
    sigs = {}
    while True:
        while i < len(data) and data[i] in " \t\r\n,":
            i += 1
        if i >= len(data) or data[i] == "]":
            break
        msg, i = dec.raw_decode(data, i)
        sigs[str(msg.get("id"))] = list(signature(msg.get("raw") or {}))
        del msg
    with open(SIGS, "w", encoding="utf-8") as f:
        json.dump(sigs, f, ensure_ascii=False)
    return sigs


if not os.path.exists(SIGS):
    print("gerando assinaturas (uma vez)...", flush=True)
    sigs = build_signatures()
else:
    with open(SIGS, encoding="utf-8") as f:
        sigs = json.load(f)

sid = int(sys.argv[1])
dest_path = sys.argv[2]

with open(os.path.join(BASE, "parts2-manifest.json"), encoding="utf-8") as f:
    parts = json.load(f)

done = None
state_path = os.path.join(BASE, "forward-state.json")
if os.path.exists(state_path):
    with open(state_path, encoding="utf-8") as f:
        state = json.load(f)
    done = {k for k, v in state.items() if v.get("status") == "done"}

expected = collections.Counter()
pending = 0
unknown = 0
for p in parts:
    if p["sid"] != sid:
        continue
    key = f"{sid}:{p['name']}"
    if done is not None and key not in done:
        pending += 1
        continue
    with open(p["path"], encoding="utf-8") as f:
        for m in json.load(f)["messages"]:
            s = sigs.get(str(m["id"]))
            if s is None:
                unknown += 1
                continue
            expected[(s[0], s[1], s[2])] += 1

if pending:
    print(f"blocos_pendentes={pending}")
    print("integro=nao_concluido")
    sys.exit(3)

with open(dest_path, encoding="utf-8") as f:
    dest = json.load(f)

found = collections.Counter()
for m in dest.get("messages", []):
    found[signature(m.get("raw") or {})] += 1

missing = expected - found
extra = found - expected

exp_n = sum(expected.values())
found_n = sum(found.values())
miss_n = sum(missing.values())
extra_n = sum(extra.values())

print(f"esperado={exp_n} encontrado={found_n} faltando={miss_n} extra={extra_n}")
if unknown:
    print(f"ids sem assinatura={unknown}")

for (text, name, size), n in list(missing.items())[:5]:
    print(f"  faltando x{n}: {name or '(sem arquivo)'} {size}B | {text[:50]!r}")
for (text, name, size), n in list(extra.items())[:5]:
    print(f"  extra x{n}: {name or '(sem arquivo)'} {size}B | {text[:50]!r}")

if miss_n == 0 and extra_n == 0:
    print("integro=sim")
    sys.exit(0)
print("integro=nao")
sys.exit(2)
