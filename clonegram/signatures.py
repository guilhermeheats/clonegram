from .atomic import atomic_write_json
from .partition import iter_messages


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


def save(sigs, out_path):
    atomic_write_json(out_path, sigs, ensure_ascii=False)


def build(raw_path, out_path):
    sigs = {}
    with open(raw_path, encoding="utf-8") as f:
        for msg in iter_messages(f):
            sigs[str(msg.get("id"))] = signature(msg.get("raw") or {})
    save(sigs, out_path)
    return len(sigs)
