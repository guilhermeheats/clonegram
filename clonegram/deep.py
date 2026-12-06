import hashlib
import json
import os
import shutil
from collections import defaultdict

from . import config, paths, verify
from .telegram import tdl


def select(expected, found, max_bytes, limit, all_=False):
    exp = defaultdict(list)
    for sig, mid in expected:
        exp[sig].append(mid)

    fou = defaultdict(list)
    for sig, did in found:
        fou[sig].append(did)

    pairs = []
    for sig, ids in exp.items():
        for mid, did in zip(ids, fou.get(sig, [])):
            size = sig[2]
            if 0 < size <= max_bytes:
                pairs.append((mid, did, size))

    pairs.sort(key=lambda item: -item[2])
    return pairs if all_ else pairs[:limit]


def sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _find_file(root):
    for dirpath, _, files in os.walk(root):
        for name in files:
            return os.path.join(dirpath, name)
    return None


def run(sid, max_mb=200, limit=5, all_=False):
    source = config.require("CLONEGRAM_SOURCE_ID", config.source_id())
    dest = config.require("CLONEGRAM_DEST_ID", config.dest_id())
    data = verify.collect(sid)
    if data["pending"]:
        print(f"blocos_pendentes={data['pending']}")
        return 3

    pairs = select(data["expected"], data["found"], max_mb << 20, limit, all_)
    print(f"arquivos={len(pairs)}")
    if not pairs:
        print("nada para verificar")
        return 0

    results = []
    ok = diff = err = 0
    for i, (mid, did, size) in enumerate(pairs, start=1):
        work = os.path.join(paths.BASE, "tmp", f"deep-{sid}-{mid}")
        shutil.rmtree(work, ignore_errors=True)
        src_dir = os.path.join(work, "src")
        dst_dir = os.path.join(work, "dst")
        r1 = tdl.download(f"https://t.me/c/{source}/{mid}", src_dir)
        r2 = tdl.download(f"https://t.me/c/{dest}/{did}", dst_dir)
        src = _find_file(src_dir)
        dst = _find_file(dst_dir)
        if r1.returncode != 0 or r2.returncode != 0 or not src or not dst:
            err += 1
            print(f"{i}/{len(pairs)} src={mid} dest={did} erro download")
            results.append({"src": mid, "dest": did, "status": "erro"})
            shutil.rmtree(work, ignore_errors=True)
            continue

        s_size = os.path.getsize(src)
        d_size = os.path.getsize(dst)
        if s_size != d_size:
            diff += 1
            print(f"{i}/{len(pairs)} src={mid} dest={did} diferente tamanho")
            results.append(
                {
                    "src": mid,
                    "dest": did,
                    "status": "diferente",
                    "src_size": s_size,
                    "dest_size": d_size,
                }
            )
        else:
            s_hash = sha256(src)
            d_hash = sha256(dst)
            if s_hash == d_hash:
                ok += 1
                print(f"{i}/{len(pairs)} src={mid} dest={did} ok")
                results.append({"src": mid, "dest": did, "status": "ok"})
            else:
                diff += 1
                print(f"{i}/{len(pairs)} src={mid} dest={did} DIFERENTE sha")
                results.append({"src": mid, "dest": did, "status": "diferente"})
        shutil.rmtree(work, ignore_errors=True)

    report = os.path.join(paths.BASE, f"deep-verify-{sid}.json")
    tmp = report + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=2)
    os.replace(tmp, report)
    print(f"resumo: ok={ok} diferentes={diff} erros={err} relatorio={report}")
    return 0 if diff == 0 and err == 0 else 2
