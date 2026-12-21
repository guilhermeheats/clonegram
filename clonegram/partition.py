import hashlib
import json
import os
import unicodedata

from .atomic import atomic_write_json
from .parts import build_units, pack_sizes, pack_units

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


def iter_messages(handle, chunk_size=1 << 20, keep=32):
    """Gera os dicts de "messages" com buffer limitado (sem ler tudo)."""
    buf = ""
    marker = '"messages"'
    index = -1
    while index == -1:
        part = handle.read(chunk_size)
        if not part:
            raise ValueError('campo "messages" ausente')
        if len(buf) > keep:
            buf = buf[-keep:]
        buf += part
        index = buf.find(marker)

    start = buf.find("[", index + len(marker))
    while start == -1:
        part = handle.read(chunk_size)
        if not part:
            raise ValueError("array messages ausente")
        buf += part
        start = buf.find("[", index + len(marker))

    buf = buf[start + 1 :]
    pos = 0
    eof = False
    decoder = json.JSONDecoder()
    while True:
        while len(buf) <= pos and not eof:
            part = handle.read(chunk_size)
            if part:
                buf += part
            else:
                eof = True
        while pos < len(buf) and buf[pos] in " \t\r\n,":
            pos += 1
        if pos >= len(buf):
            if eof:
                raise ValueError("array messages não fechado")
            continue
        if buf[pos] == "]":
            pos += 1
            while True:
                while pos < len(buf) and buf[pos] in " \t\r\n":
                    pos += 1
                if pos < len(buf):
                    break
                part = handle.read(chunk_size)
                if not part:
                    raise ValueError("objeto raiz não fechado")
                buf = part
                pos = 0
            if buf[pos] != "}":
                raise ValueError("objeto raiz inválido")
            pos += 1
            while True:
                while pos < len(buf):
                    if buf[pos] not in " \t\r\n":
                        raise ValueError("conteúdo extra após objeto raiz")
                    pos += 1
                part = handle.read(chunk_size)
                if not part:
                    return
                buf = part
                pos = 0
        try:
            msg, end = decoder.raw_decode(buf, pos)
        except json.JSONDecodeError:
            if eof:
                raise
            part = handle.read(chunk_size)
            if part:
                buf += part
            else:
                eof = True
            continue
        if not isinstance(msg, dict) or "id" not in msg:
            raise ValueError("mensagem inválida no export")
        yield msg
        pos = end
        if pos > 4 * chunk_size:
            buf = buf[pos:]
            pos = 0


def scan(raw_path, titles, signatures_out=None, signature_fn=None):
    """Lê o export raw e agrupa mensagens por tópico.

    Retorna (topics, excluded_long, excluded_filler), onde topics é
    {sid: [(message_id, size, grouped_id), ...]}. Se ``signatures_out`` for
    fornecido, ``signature_fn`` também deve ser passado para coletar
    assinaturas na mesma passada.
    """
    if (signatures_out is None) != (signature_fn is None):
        raise ValueError("signatures_out e signature_fn devem ser fornecidos juntos")
    topics_map = {}
    excluded_long = []
    excluded_filler = []

    with open(raw_path, encoding="utf-8") as f:
        for msg in iter_messages(f):
            raw = msg.get("raw") or {}
            mid = msg.get("id")
            if signatures_out is not None and signature_fn is not None:
                signatures_out[str(mid)] = signature_fn(raw)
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
                    {
                        "id": mid,
                        "topic": topic,
                        "caption_len": len(text),
                        "bytes": size,
                    }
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


def build_parts(topics_map, titles, peer_id, max_msgs=100, max_bytes=1 << 30):
    """Monta as partes em memória, sem escrever arquivos."""
    parts = []
    payloads = []
    for sid in sorted(topics_map):
        if sid == 1:
            continue
        units = build_units(sorted(topics_map[sid]))
        for idx, (chunk, nbytes) in enumerate(
            pack_units(units, max_msgs, max_bytes), start=1
        ):
            name = f"{idx:03d}.json"
            payload = json.dumps(
                {
                    "id": peer_id,
                    "messages": [{"id": mid, "type": "message"} for mid, _ in chunk],
                },
                separators=(",", ":"),
            )
            parts.append(
                {
                    "sid": sid,
                    "part": idx,
                    "name": name,
                    "count": len(chunk),
                    "bytes": nbytes,
                    "sha256": hashlib.sha256(payload.encode("utf-8")).hexdigest(),
                    "title": titles.get(sid, f"UNKNOWN-{sid}"),
                    "max_bytes": max((size for _, size in chunk), default=0),
                }
            )
            payloads.append((sid, name, payload))
    return parts, payloads


def write_built_parts(base, parts, payloads):
    parts_dir = os.path.join(base, "parts2")
    for sid, name, payload in payloads:
        out_dir = os.path.join(parts_dir, str(sid))
        os.makedirs(out_dir, exist_ok=True)
        with open(os.path.join(out_dir, name), "w", encoding="utf-8") as f:
            f.write(payload)
    for part in parts:
        part["path"] = os.path.join(parts_dir, str(part["sid"]), part["name"])
    save_manifest(os.path.join(base, "parts2-manifest.json"), parts)
    return parts


def write_parts(base, topics_map, titles, peer_id, max_msgs=100, max_bytes=1 << 30):
    parts, payloads = build_parts(
        topics_map, titles, peer_id, max_msgs=max_msgs, max_bytes=max_bytes
    )
    return write_built_parts(base, parts, payloads)


def units_index(topics_map):
    """Unidades compactas por tópico: [grouped, bytes, count]."""
    topics = {}
    for sid, items in topics_map.items():
        if sid == 1:
            continue
        units = build_units(sorted(items))
        topics[str(sid)] = [
            [grouped, sum(size for _, size in unit), len(unit)]
            for grouped, unit in units
        ]
    return topics


def save_units_index(path, raw_path, topics_map):
    stat = os.stat(raw_path)
    data = {
        "raw": {"mtime_ns": stat.st_mtime_ns, "size": stat.st_size},
        "topics": units_index(topics_map),
    }
    atomic_write_json(path, data, separators=(",", ":"))


def load_units_index(path, raw_path):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        stat = os.stat(raw_path)
    except (OSError, ValueError):
        return None
    if data.get("raw") != {"mtime_ns": stat.st_mtime_ns, "size": stat.st_size}:
        return None
    topics = data.get("topics")
    if not isinstance(topics, dict):
        return None
    return topics


def plan_from_units(topics, max_bytes):
    """Plano de partes a partir do índice: {sid: [(bytes, count), ...]}."""
    plan = {}
    for sid, units in topics.items():
        plan[int(sid)] = pack_sizes([(unit[1], unit[2]) for unit in units], max_bytes)
    return plan


def save_manifest(path, manifest):
    atomic_write_json(path, manifest, ensure_ascii=False, indent=2)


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
