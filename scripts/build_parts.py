#!/usr/bin/env python3
import json
import os
import unicodedata

HOME = os.path.expanduser("~")
BASE = os.environ.get("TGCLONE_DIR") or os.path.join(HOME, "Projects", "tg-clone")
from config import SOURCE_ID, require

PEER_ID = require("TGCLONE_SOURCE_ID", SOURCE_ID)
SRC = os.path.join(BASE, "full-raw.json")
PARTS_DIR = os.path.join(BASE, "parts2")
MAX_MSGS = 100
MAX_BYTES = 1 << 30
CAPTION_LIMIT = 1024
FILLERS = set("\u200b\u200c\u200d\u2060\ufeff\u3164\u2800\u00a0 \t\r\n")


def is_filler(text):
    return bool(text) and all(
        ch in FILLERS or unicodedata.category(ch) == "Cf" for ch in text
    )


with open(os.path.join(BASE, "source-topics.json"), encoding="utf-8") as f:
    titles = {t["id"]: t["title"] for t in json.load(f)}

with open(SRC, encoding="utf-8") as f:
    data = f.read()

start = data.index('"messages"')
start = data.index("[", start) + 1
dec = json.JSONDecoder()
i = start

topics = {}
excluded_long = []
excluded_filler = []

while True:
    while i < len(data) and data[i] in " \t\r\n,":
        i += 1
    if i >= len(data) or data[i] == "]":
        break
    msg, i = dec.raw_decode(data, i)
    raw = msg.get("raw") or {}
    mid = msg.get("id")
    text = raw.get("Message") or ""
    media = raw.get("Media")
    rt = raw.get("ReplyTo") or {}

    if mid in titles:
        topic = mid
    elif not rt:
        topic = 1
    else:
        top = rt.get("ReplyToTopID") or 0
        topic = top if top > 0 else (rt.get("ReplyToMsgID") or 1)
        if topic not in titles:
            topic = 1

    m = media or {}
    doc = m.get("Document") or {}
    size = doc.get("Size") or 0

    if media and len(text) > CAPTION_LIMIT:
        excluded_long.append(
            {"id": mid, "topic": topic, "caption_len": len(text), "bytes": size}
        )
        del msg
        continue

    if not media and is_filler(text):
        excluded_filler.append({"id": mid, "topic": topic})
        del msg
        continue

    topics.setdefault(topic, []).append((mid, size, raw.get("GroupedID") or None))
    del msg

os.makedirs(PARTS_DIR, exist_ok=True)
manifest = []

for sid in sorted(topics):
    if sid == 1:
        continue
    items = sorted(topics[sid])

    units = []
    for mid, size, grouped in items:
        if grouped and units and units[-1][0] == grouped:
            units[-1][1].append((mid, size))
        else:
            units.append((grouped, [(mid, size)]))

    part_idx = 0
    cursor = 0
    while cursor < len(units):
        chunk = []
        nbytes = 0
        while cursor < len(units):
            unit = units[cursor][1]
            ubytes = sum(s for _, s in unit)
            if chunk and (
                len(chunk) + len(unit) > MAX_MSGS or nbytes + ubytes > MAX_BYTES
            ):
                break
            chunk.extend(unit)
            nbytes += ubytes
            cursor += 1
        part_idx += 1
        out_dir = os.path.join(PARTS_DIR, str(sid))
        os.makedirs(out_dir, exist_ok=True)
        name = f"{part_idx:03d}.json"
        path = os.path.join(out_dir, name)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(
                {
                    "id": PEER_ID,
                    "messages": [{"id": mid, "type": "message"} for mid, _ in chunk],
                },
                f,
                separators=(",", ":"),
            )
        manifest.append(
            {
                "sid": sid,
                "part": part_idx,
                "name": name,
                "path": path,
                "count": len(chunk),
                "bytes": nbytes,
                "title": titles.get(sid, f"UNKNOWN-{sid}"),
            }
        )

with open(os.path.join(BASE, "parts2-manifest.json"), "w", encoding="utf-8") as f:
    json.dump(manifest, f, ensure_ascii=False, indent=2)
with open(os.path.join(BASE, "excluded-long.json"), "w", encoding="utf-8") as f:
    json.dump(excluded_long, f, ensure_ascii=False, indent=2)
with open(os.path.join(BASE, "excluded-filler.json"), "w", encoding="utf-8") as f:
    json.dump(excluded_filler, f, ensure_ascii=False, indent=2)

print(f"topics={len(set(m['sid'] for m in manifest))} parts={len(manifest)}")
print(f"bytes_total={sum(m['bytes'] for m in manifest) / 1024**4:.2f} TiB")
print(
    f"excluidas_legenda={len(excluded_long)} ({sum(e['bytes'] for e in excluded_long) / 1024**3:.1f} GiB)"
)
print(f"excluidas_invisiveis={len(excluded_filler)}")
