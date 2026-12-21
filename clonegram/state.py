import json
import os

from . import atomic


def load(path):
    if not os.path.exists(path):
        return {}
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except json.JSONDecodeError as exc:
        raise SystemExit(f"erro: JSON inválido em {path}: {exc}") from exc


def save(path, state):
    atomic.atomic_write_json(path, state, ensure_ascii=False, indent=2)


def stamp(path):
    try:
        stat = os.stat(path)
    except OSError:
        return None
    return (stat.st_mtime_ns, stat.st_size, stat.st_ino)


VALID_WORKER_STATES = ("complete", "failed_exhausted")


def valid_worker_state(data, manifest_path):
    if not isinstance(data, dict):
        return {}
    if data.get("state") not in VALID_WORKER_STATES:
        return {}
    recorded = data.get("manifest")
    current = stamp(manifest_path)
    if current is None:
        return {}
    if not isinstance(recorded, (list, tuple)) or len(recorded) != 3:
        return {}
    if tuple(recorded) != current:
        return {}
    return data


def done_keys(state):
    return {k for k, v in state.items() if v.get("status") == "done"}


def part_matches(rec, part):
    """True quando o estado done ainda corresponde ao bloco do manifesto."""
    if (
        rec.get("count") is not None
        and part.get("count") is not None
        and rec["count"] != part["count"]
    ):
        return False
    if rec.get("bytes") and part.get("bytes") and rec["bytes"] != part["bytes"]:
        return False
    rec_sha = rec.get("sha256")
    part_sha = part.get("sha256")
    if rec_sha and part_sha:
        return rec_sha == part_sha
    return True


def is_done(rec, part):
    return rec.get("status") == "done" and part_matches(rec, part)


def failed(state):
    return [k for k, v in state.items() if v.get("status") == "failed"]
