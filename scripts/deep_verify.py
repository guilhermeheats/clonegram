#!/usr/bin/env python3
import argparse
import collections
import hashlib
import json
import os
import shutil
import subprocess
import sys

HOME = os.path.expanduser("~")
BASE = os.environ.get("TGCLONE_DIR") or os.path.join(HOME, "Projects", "tg-clone")
from config import SOURCE_ID, DEST_ID, require

RAW_CHAT = str(require("TGCLONE_SOURCE_ID", SOURCE_ID))
DEST_CHAT = str(require("TGCLONE_DEST_ID", DEST_ID))
SIGS = os.path.join(BASE, "signatures.json")


def load(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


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


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def find_file(root):
    for dirpath, _, files in os.walk(root):
        for name in files:
            return os.path.join(dirpath, name)
    return None


def download(url, outdir):
    os.makedirs(outdir, exist_ok=True)
    proc = subprocess.run(
        ["tdl", "dl", "-u", url, "-d", outdir],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return proc.returncode


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sid", type=int, required=True)
    ap.add_argument("--dest", required=True)
    ap.add_argument("--max-mb", type=int, default=200)
    ap.add_argument("--limit", type=int, default=5)
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--plan", action="store_true")
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()

    if not args.plan and not args.apply:
        ap.error("use --plan ou --apply")
    if not os.path.exists(SIGS):
        print("erro: signatures.json ausente; rode verify-topic antes")
        return 1

    sigs = load(SIGS)
    parts = load(os.path.join(BASE, "parts2-manifest.json"))
    state = (
        load(os.path.join(BASE, "forward-state.json"))
        if os.path.exists(os.path.join(BASE, "forward-state.json"))
        else {}
    )
    done = {k for k, v in state.items() if v.get("status") == "done"}

    expected = []
    pending = 0
    for p in parts:
        if p["sid"] != args.sid:
            continue
        if f"{args.sid}:{p['name']}" not in done:
            pending += 1
            continue
        for m in load(p["path"])["messages"]:
            s = sigs.get(str(m["id"]))
            if s is not None:
                expected.append((tuple(s), m["id"]))

    if pending:
        print(f"blocos_pendentes={pending}")
        return 3

    dest = load(args.dest)
    found = [(signature(m.get("raw") or {}), m["id"]) for m in dest.get("messages", [])]

    exp_by = collections.defaultdict(list)
    for sig, mid in expected:
        exp_by[sig].append(mid)
    found_by = collections.defaultdict(list)
    for sig, did in found:
        found_by[sig].append(did)

    pairs = []
    for sig, ids in exp_by.items():
        dids = found_by.get(sig, [])
        for mid, did in zip(ids, dids):
            pairs.append((mid, did, sig[2]))

    max_bytes = args.max_mb * 1024 * 1024
    candidates = [(mid, did, size) for mid, did, size in pairs if 0 < size <= max_bytes]
    candidates.sort(key=lambda x: -x[2])
    if not args.all:
        candidates = candidates[: args.limit]

    total = sum(size for _, _, size in candidates)
    print(
        f"arquivos={len(candidates)} bytes={total} maior={candidates[0][2] if candidates else 0}"
    )

    if args.plan:
        for mid, did, size in candidates[:10]:
            print(f"  src={mid} dest={did} {size / 1024 / 1024:.1f}MiB")
        return 0

    if not candidates:
        print("nada para verificar")
        return 0

    work_root = os.path.join(BASE, "tmp", f"deep-{args.sid}")
    os.makedirs(work_root, exist_ok=True)
    free = shutil.disk_usage(work_root).free
    if free < max(size for _, _, size in candidates) * 3:
        print("erro: espaço insuficiente em disco para o maior arquivo")
        return 1

    results = []
    ok = diff = err = 0
    for i, (mid, did, size) in enumerate(candidates, start=1):
        d = os.path.join(work_root, str(mid))
        shutil.rmtree(d, ignore_errors=True)
        src_dir = os.path.join(d, "src")
        dst_dir = os.path.join(d, "dst")
        os.makedirs(src_dir, exist_ok=True)
        os.makedirs(dst_dir, exist_ok=True)

        r1 = download(f"https://t.me/c/{RAW_CHAT}/{mid}", src_dir)
        r2 = download(f"https://t.me/c/{DEST_CHAT}/{did}", dst_dir)
        src = find_file(src_dir)
        dst = find_file(dst_dir)

        if r1 != 0 or r2 != 0 or not src or not dst:
            err += 1
            print(f"{i}/{len(candidates)} src={mid} dest={did} erro download")
            results.append({"src": mid, "dest": did, "status": "erro"})
            shutil.rmtree(d, ignore_errors=True)
            continue

        s_size = os.path.getsize(src)
        d_size = os.path.getsize(dst)
        if s_size != d_size:
            diff += 1
            print(
                f"{i}/{len(candidates)} src={mid} dest={did} diferente tamanho {s_size}/{d_size}"
            )
            results.append(
                {
                    "src": mid,
                    "dest": did,
                    "status": "diferente",
                    "src_size": s_size,
                    "dest_size": d_size,
                }
            )
            shutil.rmtree(d, ignore_errors=True)
            continue

        s_hash = sha256(src)
        d_hash = sha256(dst)
        if s_hash == d_hash:
            ok += 1
            print(
                f"{i}/{len(candidates)} src={mid} dest={did} {size / 1024 / 1024:.1f}MiB ok"
            )
            results.append({"src": mid, "dest": did, "status": "ok", "sha256": s_hash})
        else:
            diff += 1
            print(f"{i}/{len(candidates)} src={mid} dest={did} DIFERENTE sha")
            results.append(
                {
                    "src": mid,
                    "dest": did,
                    "status": "diferente",
                    "src_sha256": s_hash,
                    "dest_sha256": d_hash,
                }
            )
        shutil.rmtree(d, ignore_errors=True)

    shutil.rmtree(work_root, ignore_errors=True)
    report = os.path.join(BASE, f"deep-verify-{args.sid}.json")
    with open(report, "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=2)

    print(f"resumo: ok={ok} diferentes={diff} erros={err} relatorio={report}")
    return 0 if diff == 0 and err == 0 else 2


if __name__ == "__main__":
    sys.exit(main())
