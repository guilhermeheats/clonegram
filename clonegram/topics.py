import time
import unicodedata

from .state import load, save

FILLERS = set("\u200b\u200c\u200d\u2060\ufeff\u3164\u2800")
FILLERS_TEXT = "".join(FILLERS) + " \t\r\n\u00a0"


def normalize(title, fallback):
    text = (title or "").strip(FILLERS_TEXT)
    text = "".join(ch for ch in text if unicodedata.category(ch) != "Cf")
    text = text.strip()
    if not text:
        return fallback
    return text[:128]


def create(bot, manifest, dest_path, delay=0.4):
    state = load(dest_path)
    failures = []
    for idx, item in enumerate(manifest.get("topics", []), start=1):
        sid = item["source_topic"]
        if sid == 1:
            state.setdefault(
                "1",
                {
                    "source_topic": 1,
                    "title": "General",
                    "thread_id": 1,
                    "count": item.get("count", 0),
                    "general": True,
                },
            )
            save(dest_path, state)
            continue
        if str(sid) in state and state[str(sid)].get("thread_id"):
            continue

        title = normalize(item.get("title", ""), f"Topic {idx}")
        resp = None
        for _ in range(6):
            resp = bot.create_topic(title)
            if resp.get("ok"):
                break
            if resp.get("error_code") == 429:
                wait = int((resp.get("parameters") or {}).get("retry_after", 5))
                time.sleep(wait + 1)
                continue
            break

        if not resp or not resp.get("ok"):
            error = resp.get("description") if resp else "error"
            failures.append({"sid": sid, "title": title, "error": error})
            print(f"FAIL {sid}: {error}", flush=True)
            continue

        state[str(sid)] = {
            "source_topic": sid,
            "title": title,
            "thread_id": resp["result"]["message_thread_id"],
            "count": item.get("count", 0),
        }
        save(dest_path, state)
        print(f"ok [{state[str(sid)]['thread_id']}] {title[:60]}", flush=True)
        time.sleep(delay)

    return state, failures
