import json
import os


def doc_name(doc):
    name = doc.get("FileName") or ""
    if not name:
        for attr in doc.get("Attributes") or []:
            if attr.get("FileName"):
                name = attr["FileName"]
                break
    return name


def signature(raw):
    """(texto, nome do arquivo, tamanho) — fotos ficam sem nome/tamanho."""
    media = raw.get("Media") or {}
    if media.get("Photo"):
        return (raw.get("Message") or "", "", 0)
    doc = media.get("Document") or {}
    if doc:
        return (raw.get("Message") or "", doc_name(doc), doc.get("Size") or 0)
    return (raw.get("Message") or "", "", 0)


def build(raw_path, out_path):
    """Lê o export raw e grava signatures.json de forma atômica."""
    with open(raw_path, encoding="utf-8") as f:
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
        sigs[str(msg.get("id"))] = signature(msg.get("raw") or {})
        del msg

    tmp = out_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(sigs, f, ensure_ascii=False)
    os.replace(tmp, out_path)
    return len(sigs)
