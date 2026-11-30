#!/usr/bin/env python3
import json
import os

HOME = os.path.expanduser("~")
BASE = os.environ.get("TGCLONE_DIR") or os.path.join(HOME, "Projects", "tg-clone")
SIGS = os.path.join(BASE, "signatures.json")
MANIFEST = os.path.join(BASE, "parts2-manifest.json")

with open(SIGS, encoding="utf-8") as f:
    sigs = json.load(f)

with open(MANIFEST, encoding="utf-8") as f:
    parts = json.load(f)

for p in parts:
    with open(p["path"], encoding="utf-8") as f:
        ids = [m["id"] for m in json.load(f)["messages"]]
    mx = 0
    for mid in ids:
        s = sigs.get(str(mid))
        if s and s[2] > mx:
            mx = s[2]
    p["max_bytes"] = mx

with open(MANIFEST + ".v1", "w", encoding="utf-8") as f:
    json.dump(parts, f, ensure_ascii=False, indent=2)

tmp = MANIFEST + ".tmp"
with open(tmp, "w", encoding="utf-8") as f:
    json.dump(parts, f, ensure_ascii=False, indent=2)
os.replace(tmp, MANIFEST)

ram = [p for p in parts if p["max_bytes"] <= 100 << 20]
disk = [p for p in parts if p["max_bytes"] > 100 << 20]
print(
    f"parts={len(parts)} ram={len(ram)} ({sum(p['bytes'] for p in ram) / 1024**4:.2f} TiB)"
)
print(f"disk={len(disk)} ({sum(p['bytes'] for p in disk) / 1024**4:.2f} TiB)")
