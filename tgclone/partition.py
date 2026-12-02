import hashlib
import json
import os
import unicodedata

from .parts import build_units, pack_units

FILLERS = set("\u200b\u200c\u200d\u2060\ufeff\u3164\u2800\u00a0 \t\r\n")
CAPTION_LIMIT = 1024


def is_filler(text):
    return bool(text) and all(
        ch in FILLERS or unicodedata.category(ch) == "Cf" for ch in text
    )


def media_size(media):
    media = media or {}
    photo = media.get("Photo") or {}
    if photo:
        return max(
            (item.get("Size") or 0 for item in photo.get("Sizes") or []),
            default=0,
        )
    doc = media.get("Document") or {}
    return doc.get("Size") or 0


def scan(raw_path, titles):
    """Lê o export raw e agrupa mensagens por tópico.

    Retorna (topics, excluded_long, excluded_filler), onde topics é
    {sid: [(message_id, size, grouped_id), ...]}.
    """
    with open(raw_path, encoding="utf-8") as f:
        data = f.read()

    start = data.index('"messages"')
    start = data.index("[", start) + 1
    dec = json.JSONDecoder()
    i = start

    topics_map = {}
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
        reply = raw.get("ReplyTo") or {}

        if mid in titles:
            topic = mid
        elif not reply:
            topic = 1
        else:
            top = reply.get("ReplyToTopID") or 0
            topic = top if top > 0 else (reply.get("ReplyToMsgID") or 1)
            if topic not in titles:
                topic = 1

        size = media_size(media)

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

        topics_map.setdefault(topic, []).append(
            (mid, size, raw.get("GroupedID") or None)
        )
        del msg

    return topics_map, excluded_long, excluded_filler


def write_parts(base, topics_map, titles, peer_id, max_msgs=100, max_bytes=1 << 30):
    parts_dir = os.path.join(base, "parts2")
    manifest = []

    for sid in sorted(topics_map):
        if sid == 1:
            continue
        units = build_units(sorted(topics_map[sid]))
        for idx, (chunk, nbytes) in enumerate(
            pack_units(units, max_msgs, max_bytes), start=1
        ):
            out_dir = os.path.join(parts_dir, str(sid))
            os.makedirs(out_dir, exist_ok=True)
            name = f"{idx:03d}.json"
            path = os.path.join(out_dir, name)
            payload = json.dumps(
                {
                    "id": peer_id,
                    "messages": [{"id": mid, "type": "message"} for mid, _ in chunk],
                },
                separators=(",", ":"),
            )
            with open(path, "w", encoding="utf-8") as f:
                f.write(payload)
            manifest.append(
                {
                    "sid": sid,
                    "part": idx,
                    "name": name,
                    "path": path,
                    "count": len(chunk),
                    "bytes": nbytes,
                    "sha256": hashlib.sha256(payload.encode("utf-8")).hexdigest(),
                    "title": titles.get(sid, f"UNKNOWN-{sid}"),
                    "max_bytes": 0,
                }
            )

    save_manifest(os.path.join(base, "parts2-manifest.json"), manifest)
    return manifest


def save_manifest(path, manifest):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def add_max_bytes(manifest, sizes):
    for p in manifest:
        with open(p["path"], encoding="utf-8") as f:
            ids = [m["id"] for m in json.load(f)["messages"]]
        maximum = 0
        for mid in ids:
            value = sizes.get(str(mid))
            if isinstance(value, (list, tuple)):
                value = value[2] if len(value) > 2 else 0
            value = value or 0
            if value > maximum:
                maximum = value
        p["max_bytes"] = maximum
    return manifest


def topics_manifest(manifest):
    grouped = {}
    order = []
    for p in manifest:
        sid = p["sid"]
        if sid not in grouped:
            grouped[sid] = {
                "source_topic": sid,
                "title": p["title"],
                "count": 0,
            }
            order.append(sid)
        grouped[sid]["count"] += p["count"]
    return {"topics": [grouped[sid] for sid in order]}
