#!/usr/bin/env python3
import json
import os
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request

HOME = os.path.expanduser("~")
BASE = os.environ.get("TGCLONE_DIR") or os.path.join(HOME, "Projects", "tg-clone")
from config import CHAT_ID as CFG_CHAT_ID, require

CHAT_ID = require("TGCLONE_CHAT_ID", CFG_CHAT_ID)
STATE_PATH = os.path.join(BASE, "dest-topics.json")

with open(os.path.join(HOME, ".config/tgclone/bot.token"), encoding="utf-8") as f:
    TOKEN = f.read().strip()
API = f"https://api.telegram.org/bot{TOKEN}"

with open(os.path.join(BASE, "topics-manifest.json"), encoding="utf-8") as f:
    manifest = json.load(f)

state = {}
if os.path.exists(STATE_PATH):
    with open(STATE_PATH, encoding="utf-8") as f:
        state = json.load(f)

FILLERS = "\u200b\u200c\u200d\u2060\ufeff\u3164\u2800"


def normalize(title, fallback):
    t = title.strip(FILLERS + " \t\r\n\u00a0")
    t = "".join(ch for ch in t if unicodedata.category(ch) != "Cf")
    t = t.strip()
    if not t:
        return fallback
    return t[:128]


def call(method, params, attempt=0):
    data = urllib.parse.urlencode(params).encode()
    req = urllib.request.Request(f"{API}/{method}", data=data)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        body = e.read().decode()
        try:
            payload = json.loads(body)
        except Exception:
            payload = {"ok": False, "description": body}
        code = payload.get("error_code")
        if code == 429:
            wait = int(payload.get("parameters", {}).get("retry_after", 5))
            print(f"429 aguardando {wait}s", flush=True)
            time.sleep(wait + 1)
            return call(method, params, attempt + 1)
        if code and code >= 500 and attempt < 3:
            time.sleep(5)
            return call(method, params, attempt + 1)
        return payload
    except Exception as e:
        if attempt < 3:
            time.sleep(5)
            return call(method, params, attempt + 1)
        return {"ok": False, "description": str(e)}


created = 0
failed = []

for idx, t in enumerate(manifest["topics"], start=1):
    sid = t["source_topic"]
    if sid == 1:
        state.setdefault(
            "1",
            {
                "source_topic": 1,
                "title": "General",
                "thread_id": 1,
                "count": t["count"],
                "general": True,
            },
        )
        continue
    existing = state.get(str(sid))
    if existing and existing.get("thread_id"):
        continue

    title = normalize(t["title"], f"Tópico {idx}")
    res = call("createForumTopic", {"chat_id": CHAT_ID, "name": title})
    if res.get("ok"):
        thread_id = res["result"]["message_thread_id"]
        state[str(sid)] = {
            "source_topic": sid,
            "title": title,
            "thread_id": thread_id,
            "count": t["count"],
        }
        created += 1
        print(
            f"ok {created}: [{thread_id}] {title[:60]} ({t['count']} msgs)", flush=True
        )
    else:
        failed.append(
            {"source_topic": sid, "title": title, "error": res.get("description")}
        )
        print(f"FAIL {sid} {title[:60]}: {res.get('description')}", flush=True)

    with open(STATE_PATH, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)
    time.sleep(0.4)

with open(STATE_PATH, "w", encoding="utf-8") as f:
    json.dump(state, f, ensure_ascii=False, indent=2)

print(f"criados_agora={created} total={len(state)} falhas={len(failed)}")
if failed:
    print(json.dumps(failed, ensure_ascii=False, indent=2))
