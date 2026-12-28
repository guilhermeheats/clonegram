import hashlib
import json
import os
import statistics
import sys

from . import config, partition, paths, signatures, sizes, topics
from .atomic import atomic_write_json, cleanup_stale_temps, commit_temp, prepare_temp
from .state import is_done
from .state import load as load_state
from .state import save as save_state
from .telegram import tdl
from .telegram.bot import Bot

SAFE_BYTES = 2 << 30
MAX_BYTES = 4 << 30


def block_bytes(gb, mb):
    gb = int(gb or 0)
    mb = int(mb or 0)
    if gb < 0 or mb < 0:
        raise SystemExit("error: negative block size")
    total = (gb << 30) + (mb << 20)
    if total <= 0:
        raise SystemExit("error: block size must be > 0")
    return total


def resolve_size(size=None, block_gb=None, block_mb=None):
    if size is not None and (block_gb is not None or block_mb is not None):
        raise SystemExit("error: use --size or --block-gb/--block-mb, not both")
    if size is not None:
        try:
            value = sizes.parse_size(size)
        except ValueError as exc:
            raise SystemExit(f"error: {exc}") from exc
    elif block_gb is not None or block_mb is not None:
        value = block_bytes(block_gb, block_mb)
    else:
        value = 2 << 30
    if value > MAX_BYTES:
        raise SystemExit(
            f"error: block of {sizes.format_size(value)} exceeds the 4GiB cap"
        )
    return value


def _titles():
    try:
        data = _load(paths.SOURCE_TOPICS)
    except OSError:
        raise SystemExit(
            f"error: {paths.SOURCE_TOPICS} missing; run the full bootstrap first"
        ) from None
    return {int(item["id"]): item["title"] for item in data}


def _units(titles):
    units = partition.load_units_index(paths.UNITS, paths.RAW)
    if units is not None:
        return units
    topics_map, _, _ = partition.scan(paths.RAW, titles)
    partition.save_units_index(paths.UNITS, paths.RAW, topics_map)
    return partition.units_index(topics_map)


def _one_part_per_topic(units):
    return {
        int(sid): [(sum(unit[1] for unit in items), sum(unit[2] for unit in items))]
        for sid, items in units.items()
    }


def _part_ids(sid, name):
    path = paths.part_path(sid, name)
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError("payload is not an object")
        messages = data.get("messages", [])
        if not isinstance(messages, list):
            raise ValueError("invalid messages")
        return {int(message["id"]) for message in messages}
    except (OSError, ValueError, TypeError, KeyError) as exc:
        raise SystemExit(
            f"error: done block payload {sid}:{name} missing/invalid: {exc}"
        ) from None


def _preserved_parts(old_manifest, old_state):
    preserved = {}
    done_ids = {}
    for part in old_manifest:
        sid = int(part["sid"])
        name = part["name"]
        record = old_state.get(f"{sid}:{name}")
        if not is_done(record or {}, part):
            continue
        ids = _part_ids(sid, name)
        if not ids:
            raise SystemExit(f"error: done block without messages: {sid}:{name}")
        kept = dict(part)
        kept["path"] = paths.part_path(sid, name)
        preserved.setdefault(sid, []).append(kept)
        done_ids.setdefault(sid, set()).update(ids)
    return preserved, done_ids


def _payload_part(sid, index, chunk, source, title):
    name = f"{index:03d}.json"
    payload = json.dumps(
        {
            "id": source,
            "messages": [{"id": mid, "type": "message"} for mid, _ in chunk],
        },
        separators=(",", ":"),
    )
    return (
        {
            "sid": sid,
            "part": index,
            "name": name,
            "path": paths.part_path(sid, name),
            "count": len(chunk),
            "bytes": sum(size for _, size in chunk),
            "sha256": hashlib.sha256(payload.encode("utf-8")).hexdigest(),
            "title": title,
            "max_bytes": max((size for _, size in chunk), default=0),
        },
        (sid, name, payload),
    )


def _content_manifest(topics_map, titles, source, target, old_manifest, old_state):
    preserved, done_ids = _preserved_parts(old_manifest, old_state)
    max_old = {}
    for part in old_manifest:
        sid = int(part["sid"])
        number = int(part.get("part") or str(part.get("name", "0")).split(".", 1)[0])
        max_old[sid] = max(max_old.get(sid, 0), number)
    parts = []
    payloads = []
    preserved_keys = set()
    new_blocks = 0
    sids = sorted((set(topics_map) | set(preserved)) - {1})
    for sid in sids:
        title = titles.get(sid, f"UNKNOWN-{sid}")
        for part in preserved.get(sid, []):
            parts.append(part)
            preserved_keys.add(f"{sid}:{part['name']}")
        done = done_ids.get(sid, set())
        uncovered = []
        for grouped, unit in partition.build_units(sorted(topics_map.get(sid, []))):
            ids = {mid for mid, _ in unit}
            overlap = ids & done
            if overlap:
                if overlap != ids:
                    raise SystemExit(
                        f"error: content partially complete in sid={sid} "
                        "(album spanning done and pending blocks)"
                    )
                continue
            uncovered.append((grouped, unit))
        start = max_old.get(sid, 0) + 1
        chunks = partition.pack_units(uncovered, 10**9, target) if uncovered else []
        for offset, (chunk, _nbytes) in enumerate(chunks):
            record, payload = _payload_part(sid, start + offset, chunk, source, title)
            parts.append(record)
            payloads.append(payload)
            new_blocks += 1
    return parts, payloads, preserved_keys, len(preserved_keys), new_blocks


def _content_state(old_state, preserved_keys):
    return {key: value for key, value in old_state.items() if key in preserved_keys}


def _affected_done_keys(old_manifest, changed, state):
    old_parts = {(int(part["sid"]), part["name"]): part for part in old_manifest}
    affected = []
    for key, value in state.items():
        if value.get("status") != "done":
            continue
        sid_text, _, name = key.partition(":")
        try:
            sid = int(sid_text)
        except ValueError:
            continue
        if sid not in changed:
            continue
        part = old_parts.get((sid, name))
        if part is None or is_done(value, part):
            affected.append(key)
    return affected


def _impact(plan):
    try:
        old_manifest = _load(paths.MANIFEST)
    except (OSError, ValueError):
        old_manifest = []
    old = {}
    for part in old_manifest:
        old[(int(part["sid"]), part["name"])] = (
            part.get("bytes"),
            part.get("count"),
        )
    new = {}
    for sid, parts in plan.items():
        for index, (nbytes, count) in enumerate(parts, start=1):
            new[(sid, f"{index:03d}.json")] = (nbytes, count)
    changed = {
        key[0] for key in old.keys() | new.keys() if old.get(key) != new.get(key)
    }
    state = load_state(paths.STATE)
    keys = _affected_done_keys(old_manifest, changed, state)
    return {
        "changed_sids": len(changed),
        "done_affected": len(keys),
        "redo_bytes": sum(int(state[key].get("bytes") or 0) for key in keys),
    }


def plan(size=None, split=True, block_gb=None, block_mb=None, content_aware=False):
    target = resolve_size(size, block_gb, block_mb)
    if not os.path.exists(paths.RAW):
        raise SystemExit(f"error: {paths.RAW} missing; run the full bootstrap once")
    titles = _titles()
    if content_aware:
        if not split:
            raise SystemExit("error: --content-aware requires split blocks")
        old_manifest = _load(paths.MANIFEST) if os.path.exists(paths.MANIFEST) else []
        old_state = load_state(paths.STATE)
        topics_map, _, _ = partition.scan(paths.RAW, titles)
        parts, _payloads, _keys, preserved, new_blocks = _content_manifest(
            topics_map,
            titles,
            config.source_id() or 0,
            target,
            old_manifest,
            old_state,
        )
        block_sizes = [part["bytes"] for part in parts]
        largest_map = {}
        for part in parts:
            sid = int(part["sid"])
            largest_map[sid] = max(largest_map.get(sid, 0), part["bytes"])
        largest = sorted(largest_map.items(), key=lambda item: -item[1])[:5]
        data = {
            "size": target,
            "size_human": sizes.format_size(target),
            "split": True,
            "content_aware": True,
            "topics": len(largest_map),
            "blocks": len(block_sizes),
            "bytes": sum(block_sizes),
            "bytes_human": sizes.format_size(sum(block_sizes)),
            "min": min(block_sizes) if block_sizes else 0,
            "median": int(statistics.median(block_sizes)) if block_sizes else 0,
            "max": max(block_sizes) if block_sizes else 0,
            "over_4gib": sum(1 for nbytes in block_sizes if nbytes > MAX_BYTES),
            "largest": [
                {"sid": sid, "bytes": nbytes, "human": sizes.format_size(nbytes)}
                for sid, nbytes in largest
            ],
            "done_affected": 0,
            "changed_sids": 0,
            "redo_bytes": 0,
            "done_preserved": preserved,
            "new_blocks": new_blocks,
        }
        return data

    units = _units(titles)
    if split:
        parts = partition.plan_from_units(units, target)
    else:
        biggest = sorted(
            (
                (int(sid), sum(unit[1] for unit in items))
                for sid, items in units.items()
            ),
            key=lambda item: -item[1],
        )
        if biggest and biggest[0][1] > MAX_BYTES:
            raise SystemExit(
                "error: --no-split not viable; largest topic "
                f"{sizes.format_size(biggest[0][1])} > 4GiB (sid={biggest[0][0]}). "
                "Use --size 2GiB."
            )
        parts = _one_part_per_topic(units)

    block_sizes = [nbytes for values in parts.values() for nbytes, _ in values]
    largest = sorted(
        (
            (sid, max((nbytes for nbytes, _ in values), default=0))
            for sid, values in parts.items()
        ),
        key=lambda item: -item[1],
    )[:5]
    data = {
        "size": target,
        "size_human": sizes.format_size(target),
        "split": bool(split),
        "topics": len(parts),
        "blocks": len(block_sizes),
        "bytes": sum(block_sizes),
        "bytes_human": sizes.format_size(sum(block_sizes)),
        "min": min(block_sizes) if block_sizes else 0,
        "median": int(statistics.median(block_sizes)) if block_sizes else 0,
        "max": max(block_sizes) if block_sizes else 0,
        "over_4gib": sum(1 for nbytes in block_sizes if nbytes > MAX_BYTES),
        "largest": [
            {"sid": sid, "bytes": nbytes, "human": sizes.format_size(nbytes)}
            for sid, nbytes in largest
        ],
    }
    data["content_aware"] = False
    data.update(_impact(parts))
    return data


def dry_run(
    size=None,
    split=None,
    block_gb=None,
    block_mb=None,
    as_json=False,
    content_aware=False,
):
    config.load_env_file()
    if split is None:
        split = True
    if split is False and (
        size is not None or block_gb is not None or block_mb is not None
    ):
        raise SystemExit(
            "error: --no-split cannot be combined with --size/--block-gb/--block-mb"
        )
    data = plan(
        size=size,
        split=split,
        block_gb=block_gb,
        block_mb=block_mb,
        content_aware=content_aware,
    )
    data["warning"] = data["size"] > SAFE_BYTES or data["over_4gib"] > 0
    data["needs_yes"] = data["warning"] or data["done_affected"] > 0
    if as_json:
        print(json.dumps(data, ensure_ascii=False))
        return 0

    print(f"config: {data['size_human']} ({'split' if split else 'no split'})")
    print(f"blocks: {data['blocks']} across {data['topics']} topics")
    print(
        "size: "
        f"min {sizes.format_size(data['min'])} | "
        f"median {sizes.format_size(data['median'])} | "
        f"max {sizes.format_size(data['max'])}"
    )
    if data["over_4gib"]:
        print(f"warning: {data['over_4gib']} block(s) > 4GiB (indivisible album)")
    print("largest:")
    for item in data["largest"]:
        print(f"  sid={item['sid']} {item['human']}")
    if data.get("content_aware"):
        print(
            f"impact: {data['done_preserved']} done block(s) preserved; "
            f"{data['new_blocks']} new"
        )
    elif data["done_affected"]:
        print(
            f"impact: {data['done_affected']} done block(s) will be redone "
            f"in {data['changed_sids']} topic(s)"
        )
    else:
        print("impact: no done blocks affected")
    return 0


def _load(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except json.JSONDecodeError as exc:
        raise SystemExit(f"error: invalid JSON in {path}: {exc}") from exc


def _write(path, data):
    atomic_write_json(path, data, ensure_ascii=False, indent=2)


def _remove_quiet(path):
    try:
        os.remove(path)
    except OSError:
        pass


def _preserved_parts(old_manifest, old_state):
    preserved = {}
    done_ids = {}
    for part in old_manifest:
        sid = int(part["sid"])
        name = part["name"]
        record = old_state.get(f"{sid}:{name}")
        if not is_done(record or {}, part):
            continue
        ids = _part_ids(sid, name)
        if not ids:
            raise SystemExit(f"error: done block without messages: {sid}:{name}")
        kept = dict(part)
        kept["path"] = paths.part_path(sid, name)
        preserved.setdefault(sid, []).append(kept)
        done_ids.setdefault(sid, set()).update(ids)
    return preserved, done_ids


def _validated_raw(path):
    try:
        with open(path, encoding="utf-8") as f:
            for _ in partition.iter_messages(f):
                pass
    except (OSError, ValueError):
        return False
    return True


def _export_raw(source):
    cleanup_stale_temps(paths.RAW)
    tmp = prepare_temp(paths.RAW)
    try:
        proc = tdl.export_chat(source, tmp)
        if proc.returncode != 0:
            print(f"error: export failed: {proc.stderr[-200:]}")
            return False
        if not os.path.exists(tmp) or os.path.getsize(tmp) == 0:
            print("error: empty export")
            return False
        if not _validated_raw(tmp):
            print("error: invalid export JSON")
            return False
        commit_temp(tmp, paths.RAW)
        return True
    finally:
        _remove_quiet(tmp)


def _collect_source_topics(source):
    cleanup_stale_temps(paths.CHATS)
    tmp = prepare_temp(paths.CHATS)
    try:
        proc = tdl.chat_ls(tmp)
        if proc.returncode != 0:
            print("error: tdl chat ls failed")
            return None
        try:
            data = _load(tmp)
        except (OSError, SystemExit, ValueError) as exc:
            print(f"error: invalid chats: {exc}")
            return None
        if not isinstance(data, list) or not all(
            isinstance(item, dict) for item in data
        ):
            print("error: invalid chats: expected list of objects")
            return None
        item = next((x for x in data if x.get("id") == source), None)
        if item is None:
            print(f"error: source {source} not found")
            return None
        source_topics = item.get("topics") or []
        if not source_topics:
            print("error: source has no topics (forum)")
            return None
        commit_temp(tmp, paths.CHATS)
        return source_topics
    finally:
        _remove_quiet(tmp)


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
        print(f"state invalidated: {removed} block(s) in {len(changed)} topic(s)")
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
    size=None,
    yes=False,
    content_aware=False,
):
    config.load_env_file()
    source = config.require("CLONEGRAM_SOURCE_ID", config.source_id())

    explicit_split = (
        split is not None
        or size is not None
        or block_gb is not None
        or block_mb is not None
    )
    if not force and not explicit_split and _all_ready():
        print("bootstrap: all ready")
        return 0

    rebuild = force or explicit_split
    if split is None and (
        size is not None or block_gb is not None or block_mb is not None
    ):
        split = True
    if split is None:
        if sys.stdin.isatty():
            answer = input("Split into blocks? [Y/n] ").strip().lower()
            if answer in ("", "y", "yes"):
                split = True
            elif answer in ("n", "no"):
                split = False
            else:
                raise SystemExit("error: invalid answer; use y/yes or n/no")
        else:
            split = True

    if split is False and (
        size is not None or block_gb is not None or block_mb is not None
    ):
        raise SystemExit(
            "error: --no-split cannot be combined with --size/--block-gb/--block-mb"
        )

    if content_aware and not split:
        raise SystemExit("error: --content-aware requires split blocks")

    if split:
        if (
            size is None
            and block_gb is None
            and block_mb is None
            and sys.stdin.isatty()
        ):
            raw = input("Block size (e.g. 2GiB, 512MiB) [2GiB]: ").strip()
            size = raw or "2GiB"
        max_bytes = resolve_size(size, block_gb, block_mb)
        if max_bytes > SAFE_BYTES and not yes:
            raise SystemExit(
                f"error: block of {sizes.format_size(max_bytes)} requires -y "
                f"(safe limit {sizes.format_size(SAFE_BYTES)})"
            )
        max_msgs = 10**9
        print(f"blocks: yes, {sizes.format_size(max_bytes)}")
    else:
        max_bytes = 1 << 62
        max_msgs = 10**9
        print("blocks: no (one block per topic)")

    if not os.path.exists(paths.RAW) or force:
        if skip_export:
            print("export: skipped")
            if not os.path.exists(paths.RAW):
                print("error: full-raw.json missing")
                return 1
        else:
            print("export: tdl chat export (may take ~10 min)")
            if not _export_raw(source):
                return 1

    if not os.path.exists(paths.SOURCE_TOPICS) or force:
        print("source topics: collecting")
        source_topics = _collect_source_topics(source)
        if source_topics is None:
            return 1
        _write(paths.SOURCE_TOPICS, source_topics)

    source_topics = _load(paths.SOURCE_TOPICS)
    titles = {t["id"]: t["title"] for t in source_topics}

    need_sigs = not os.path.exists(paths.SIGS) or force
    need_blocks = not os.path.exists(paths.MANIFEST) or rebuild
    if need_blocks:
        old_manifest = _load(paths.MANIFEST) if os.path.exists(paths.MANIFEST) else []
        print("blocks: splitting")
        if need_sigs:
            print("signatures: generating")
            sigs = {}
            topics_map, excluded_long, excluded_filler = partition.scan(
                paths.RAW,
                titles,
                signatures_out=sigs,
                signature_fn=signatures.signature,
            )
            signatures.save(sigs, paths.SIGS)
        else:
            topics_map, excluded_long, excluded_filler = partition.scan(
                paths.RAW, titles
            )
        if content_aware:
            state = load_state(paths.STATE)
            parts, payloads, preserved_keys, preserved, new_blocks = _content_manifest(
                topics_map,
                titles,
                source,
                max_bytes,
                old_manifest,
                state,
            )
            partition.write_built_parts(paths.BASE, parts, payloads)
            save_state(paths.STATE, _content_state(state, preserved_keys))
            _write(os.path.join(paths.BASE, "excluded-long.json"), excluded_long)
            _write(os.path.join(paths.BASE, "excluded-filler.json"), excluded_filler)
            print(f"blocks: {len(parts)} (preserved: {preserved}, new: {new_blocks})")
            manifest = parts
        else:
            if not split:
                biggest = max(
                    (
                        (sid, sum(size for _, size, _ in items))
                        for sid, items in topics_map.items()
                        if sid != 1
                    ),
                    key=lambda item: item[1],
                    default=(0, 0),
                )
                if biggest[1] > MAX_BYTES:
                    raise SystemExit(
                        "error: --no-split not viable; largest topic "
                        f"{sizes.format_size(biggest[1])} > 4GiB (sid={biggest[0]}). "
                        "Use --size 2GiB."
                    )
            parts, payloads = partition.build_parts(
                topics_map,
                titles,
                source,
                max_msgs=max_msgs,
                max_bytes=max_bytes,
            )
            changed = _changed_sids(old_manifest, parts)
            state = load_state(paths.STATE)
            affected = _affected_done_keys(old_manifest, changed, state)
            if affected and not yes:
                print(
                    f"impact: {len(affected)} done block(s) will be redone "
                    f"in {len(changed)} topic(s)"
                )
                raise SystemExit(
                    "error: re-splitting affects already-sent blocks; use -y"
                )
            partition.write_built_parts(paths.BASE, parts, payloads)
            _invalidate_changed_state(old_manifest, parts)
            _write(os.path.join(paths.BASE, "excluded-long.json"), excluded_long)
            _write(os.path.join(paths.BASE, "excluded-filler.json"), excluded_filler)
            print(f"blocks: {len(parts)}")
            manifest = parts
    elif need_sigs:
        print("signatures: generating")
        signatures.build(paths.RAW, paths.SIGS)

    if not os.path.exists(paths.TOPICS_MANIFEST) or rebuild:
        manifest = _load(paths.MANIFEST)
        _write(paths.TOPICS_MANIFEST, partition.topics_manifest(manifest))

    manifest = _load(paths.MANIFEST)
    current_topics = _load(paths.TOPICS) if os.path.exists(paths.TOPICS) else {}
    if not _topics_ready(manifest, current_topics) or rebuild:
        print("destination topics: creating via bot")
        manifest_topics = _load(paths.TOPICS_MANIFEST)
        bot = Bot.from_file(paths.BOT_TOKEN, config.chat_id())
        _, failures = topics.create(bot, manifest_topics, paths.TOPICS)
        if failures:
            print(f"error: {len(failures)} topic(s) not created")
            for item in failures[:10]:
                print(f"  sid={item['sid']}: {item['error']}")
            return 1

    print("bootstrap complete")
    return 0
