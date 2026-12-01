#!/usr/bin/env python3
import json
import os
import sys

HOME = os.path.expanduser("~")
BASE = os.environ.get("TGCLONE_DIR") or os.path.join(HOME, "Projects", "tg-clone")
RAW = os.path.join(BASE, "full-raw.json")
OUT = os.path.join(BASE, "signatures.json")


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
        return [raw.get("Message") or "", "", 0]
    doc = media.get("Document") or {}
    if doc:
        return [raw.get("Message") or "", doc_name(doc), doc.get("Size") or 0]
    return [raw.get("Message") or "", "", 0]


def main():
    if not os.path.exists(RAW):
        print(f"erro: {RAW} ausente; rode o export primeiro")
        return 1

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
        sigs[str(msg.get("id"))] = signature(msg.get("raw") or {})
        del msg

    tmp = OUT + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(sigs, f, ensure_ascii=False)
    os.replace(tmp, OUT)
    print(f"assinaturas: {len(sigs)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
