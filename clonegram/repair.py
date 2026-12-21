import json
import os

from . import config, paths, verify
from .telegram.bot import Bot
from .telegram.tdl import forward


def forward_payload(source_id, ids):
    return {
        "id": int(source_id),
        "messages": [{"id": mid, "type": "message"} for mid in ids],
    }


def peer(dest_id, thread):
    return f'{{Peer:"{dest_id}",Thread:{thread}}}'


def _token_file():
    return os.environ.get("CLONEGRAM_BOT_TOKEN_FILE") or os.path.join(
        os.path.expanduser("~"), ".config/clonegram/bot.token"
    )


def run(sid, assume_yes=False, force_extras=False):
    source = config.require("CLONEGRAM_SOURCE_ID", config.source_id())
    dest = config.require("CLONEGRAM_DEST_ID", config.dest_id())
    data = verify.collect(sid)
    if data["pending"]:
        print(f"blocos_pendentes={data['pending']}")
        return 3

    missing, extra = data["missing"], data["extra"]
    print(
        f"esperado={len(data['expected'])} encontrado={len(data['found'])} "
        f"faltando={len(missing)} extra={len(extra)}"
    )
    if not missing and not extra:
        print("nada a reparar")
        return 0

    if extra:
        print("extras (não serão apagadas sem --force-extras):")
        for did in extra[:20]:
            print(f"  id={did}")
        if len(extra) > 20:
            print(f"  ... e mais {len(extra) - 20}")

    if not assume_yes and missing:
        answer = input(f"reenviar {len(missing)} faltante(s)? [s/N] ")
        if answer.strip().lower() not in ("s", "sim", "y", "yes"):
            print("cancelado")
            return 0

    if extra and force_extras:
        bot = Bot.from_file(_token_file(), config.chat_id())
        deleted = 0
        for i in range(0, len(extra), 100):
            chunk = extra[i : i + 100]
            resp = bot.delete_messages(chunk)
            if resp.get("ok"):
                deleted += len(chunk)
            else:
                print(f"erro delete: {resp.get('description')}")
        print(f"apagadas={deleted}/{len(extra)}")
    elif extra:
        print("extras mantidas; use --force-extras para apagar")

    if missing:
        env = dict(os.environ, TMPDIR=paths.TMP_DISK)
        os.makedirs(paths.TMP_DISK, exist_ok=True)
        os.makedirs(paths.LOG_DIR, exist_ok=True)
        sent = 0
        failed = 0
        for n, i in enumerate(range(0, len(missing), 100), start=1):
            chunk = missing[i : i + 100]
            path = os.path.join(paths.TMP_DISK, f"repair-{sid}-{n}.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump(forward_payload(source, chunk), f, separators=(",", ":"))
            log_path = os.path.join(paths.LOG_DIR, f"repair-{sid}-{n}.log")
            rc, _, _ = forward(
                path,
                str(dest),
                data["thread"],
                env,
                3 * 3600,
                log_path,
            )
            if rc == 0:
                sent += len(chunk)
            else:
                failed += len(chunk)
            os.remove(path)
        print(f"reenviadas={sent}/{len(missing)} falhas={failed}")

    print("reconferindo...")
    return verify.report(verify.collect(sid))
