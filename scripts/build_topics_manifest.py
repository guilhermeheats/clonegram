#!/usr/bin/env python3
import json
import os
import sys

HOME = os.path.expanduser("~")
BASE = os.environ.get("TGCLONE_DIR") or os.path.join(HOME, "Projects", "tg-clone")
PARTS = os.path.join(BASE, "parts2-manifest.json")
OUT = os.path.join(BASE, "topics-manifest.json")


def main():
    with open(PARTS, encoding="utf-8") as f:
        parts = json.load(f)

    topics = {}
    order = []
    for p in parts:
        sid = p["sid"]
        if sid not in topics:
            topics[sid] = {"source_topic": sid, "title": p["title"], "count": 0}
            order.append(sid)
        topics[sid]["count"] += p["count"]

    data = {"topics": [topics[s] for s in order]}
    tmp = OUT + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, OUT)
    print(f"topicos: {len(order)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
