import json
import os
import sys

from . import config, partition, paths, signatures, topics
from .state import load as load_state
from .state import save as save_state
from .telegram import tdl
from .telegram.bot import Bot


def block_bytes(gb, mb):
    gb = int(gb or 0)
    mb = int(mb or 0)
    if gb < 0 or mb < 0:
        raise SystemExit("erro: tamanho de bloco negativo")
    total = (gb << 30) + (mb << 20)
    if total <= 0:
        raise SystemExit("erro: tamanho do bloco deve ser > 0")
    return total


def _load(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except json.JSONDecodeError as exc:
        raise SystemExit(f"erro: JSON inválido em {path}: {exc}") from exc


def _write(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def _changed_sids(old_manifest, new_manifest):
    old_map = {(p["sid"], p["name"]): p for p in old_manifest}
    new_map = {(p["sid"], p["name"]): p for p in new_manifest}
    changed = set()
    for key, new in new_map.items():
        old = old_map.get(key)
        if old is None:
            changed.add(key[0])
            continue
        if (old.get("count"), old.get("bytes")) != (
            new.get("count"),
            new.get("bytes"),
        ):
            changed.add(key[0])
            continue
        if old.get("sha256") and new.get("sha256") and old["sha256"] != new["sha256"]:
            changed.add(key[0])
    for key in old_map.keys() - new_map.keys():
        changed.add(key[0])
    return changed


def _invalidate_changed_state(old_manifest, new_manifest):
    changed = _changed_sids(old_manifest, new_manifest)
    if not changed:
        return 0
    state = load_state(paths.STATE)
    if not state:
        return 0
    prefixes = tuple(f"{sid}:" for sid in changed)
    remaining = {
        key: value for key, value in state.items() if not key.startswith(prefixes)
    }
    removed = len(state) - len(remaining)
    if removed:
        save_state(paths.STATE, remaining)
        print(f"estado invalidado: {removed} bloco(s) em {len(changed)} tópico(s)")
    return removed


def _topics_ready(manifest, topics):
    if not isinstance(manifest, list) or not manifest:
        return False
    if not isinstance(topics, dict):
        return False
    return all(
        str(p.get("sid")) in topics and topics[str(p.get("sid"))].get("thread_id")
        for p in manifest
    )


def _all_ready():
    required = (
        paths.RAW,
        paths.SOURCE_TOPICS,
        paths.SIGS,
        paths.MANIFEST,
        paths.TOPICS_MANIFEST,
        paths.TOPICS,
    )
    if not all(os.path.exists(p) for p in required):
        return False
    try:
        manifest = _load(paths.MANIFEST)
        topics = _load(paths.TOPICS)
    except (OSError, ValueError):
        return False
    return _topics_ready(manifest, topics)


def run(
    force=False,
    skip_export=False,
    split=None,
    block_gb=None,
    block_mb=None,
):
    config.load_env_file()
    source = config.require("TGCLONE_SOURCE_ID", config.source_id())

    explicit_split = split is not None or block_gb is not None or block_mb is not None
    if not force and not explicit_split and _all_ready():
        print("bootstrap: tudo pronto")
        return 0

    rebuild = force or explicit_split
    if split is None and (block_gb is not None or block_mb is not None):
        split = True
    if split is None:
        if sys.stdin.isatty():
            answer = input("Dividir em blocos? [S/n] ").strip().lower()
            split = answer not in ("n", "nao", "não")
        else:
            split = True

    if split:
        if block_gb is None and block_mb is None and sys.stdin.isatty():
            gb = input("Tamanho do bloco em GB [1]: ").strip() or "1"
            mb = input("Tamanho do bloco em MB [0]: ").strip() or "0"
            try:
                block_gb, block_mb = int(gb), int(mb)
            except ValueError:
                raise SystemExit("erro: use números inteiros para GB/MB")
        block_gb = 1 if block_gb is None else int(block_gb)
        block_mb = 0 if block_mb is None else int(block_mb)
        max_bytes = block_bytes(block_gb, block_mb)
        max_msgs = 10**9
        print(f"blocos: sim, {block_gb} GB + {block_mb} MB")
    else:
        max_bytes = 1 << 62
        max_msgs = 10**9
        print("blocos: não (um bloco por tópico)")

    if not os.path.exists(paths.RAW) or force:
        if skip_export:
            print("export: pulado")
            if not os.path.exists(paths.RAW):
                print("erro: full-raw.json ausente")
                return 1
        else:
            print("export: tdl chat export (pode levar ~10 min)")
            proc = tdl.export_chat(source, paths.RAW)
            if proc.returncode != 0:
                print(f"erro: export falhou: {proc.stderr[-200:]}")
                return 1

    if not os.path.exists(paths.SOURCE_TOPICS) or force:
        print("tópicos da origem: coletando")
        proc = tdl.chat_ls(paths.CHATS)
        if proc.returncode != 0:
            print("erro: tdl chat ls falhou")
            return 1
        data = _load(paths.CHATS)
        item = next((x for x in data if x.get("id") == source), None)
        if item is None:
            print(f"erro: origem {source} não encontrada")
            return 1
        source_topics = item.get("topics") or []
        if not source_topics:
            print("erro: origem sem tópicos (fórum)")
            return 1
        _write(paths.SOURCE_TOPICS, source_topics)

    source_topics = _load(paths.SOURCE_TOPICS)
    titles = {t["id"]: t["title"] for t in source_topics}

    if not os.path.exists(paths.SIGS) or force:
        print("assinaturas: gerando")
        signatures.build(paths.RAW, paths.SIGS)

    if not os.path.exists(paths.MANIFEST) or rebuild:
        old_manifest = _load(paths.MANIFEST) if os.path.exists(paths.MANIFEST) else []
        print("blocos: separando")
        topics_map, excluded_long, excluded_filler = partition.scan(paths.RAW, titles)
        sizes = {
            str(mid): size for items in topics_map.values() for mid, size, _ in items
        }
        manifest = partition.write_parts(
            paths.BASE,
            topics_map,
            titles,
            source,
            max_msgs=max_msgs,
            max_bytes=max_bytes,
        )
        partition.add_max_bytes(manifest, sizes)
        partition.save_manifest(paths.MANIFEST, manifest)
        _invalidate_changed_state(old_manifest, manifest)
        _write(os.path.join(paths.BASE, "excluded-long.json"), excluded_long)
        _write(os.path.join(paths.BASE, "excluded-filler.json"), excluded_filler)
        print(f"blocos: {len(manifest)}")

    if not os.path.exists(paths.TOPICS_MANIFEST) or rebuild:
        manifest = _load(paths.MANIFEST)
        _write(paths.TOPICS_MANIFEST, partition.topics_manifest(manifest))

    manifest = _load(paths.MANIFEST)
    current_topics = _load(paths.TOPICS) if os.path.exists(paths.TOPICS) else {}
    if not _topics_ready(manifest, current_topics) or rebuild:
        print("tópicos do destino: criando via bot")
        manifest_topics = _load(paths.TOPICS_MANIFEST)
        bot = Bot.from_file(paths.BOT_TOKEN, config.chat_id())
        _, failures = topics.create(bot, manifest_topics, paths.TOPICS)
        if failures:
            print(f"erro: {len(failures)} tópico(s) não criado(s)")
            for item in failures[:10]:
                print(f"  sid={item['sid']}: {item['error']}")
            return 1

    print("bootstrap concluído")
    return 0
