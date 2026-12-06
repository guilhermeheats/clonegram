import os

from . import config, paths
from .state import load as load_state
from .state import save as save_state
from .telegram.bot import Bot


def remove_sid(state, sid):
    prefix = f"{sid}:"
    return {k: v for k, v in state.items() if not k.startswith(prefix)}


def _token_file():
    return os.environ.get("CLONEGRAM_BOT_TOKEN_FILE") or os.path.join(
        os.path.expanduser("~"), ".config/clonegram/bot.token"
    )


def run(sid, assume_yes=False, force=False):
    config.load_env_file()
    topics = load_state(paths.TOPICS)
    info = topics.get(str(sid))
    if not info or not info.get("thread_id"):
        print(f"erro: sid {sid} sem thread no destino")
        return 1

    title = info.get("title", "")
    thread = info["thread_id"]
    print(f"tópico: {title}")
    print(f"sid:    {sid} (thread atual {thread})")
    print("aviso:  o worker será pausado; o bloco em andamento pode ser refeito")

    if not assume_yes:
        answer = input("apagar e recriar o tópico e refazer TODOS os blocos? [s/N] ")
        if answer.strip().lower() not in ("s", "sim", "y", "yes"):
            print("cancelado")
            return 0

    bot = Bot.from_file(_token_file(), config.chat_id())
    deleted = bot.delete_topic(thread)
    if not deleted.get("ok"):
        print(f"aviso: delete falhou ({deleted.get('description')})")
        if not force:
            print("erro: abortando; use --force para recriar mesmo assim")
            return 1

    created = bot.create_topic(title)
    if not created.get("ok"):
        print(f"erro: create falhou ({created.get('description')})")
        if deleted.get("ok"):
            topics.pop(str(sid), None)
            save_state(paths.TOPICS, topics)
            state = load_state(paths.STATE)
            save_state(paths.STATE, remove_sid(state, sid))
            print("mapping/estado removidos; rode bootstrap para recriar o tópico")
        return 1

    new_thread = created["result"]["message_thread_id"]
    old_topics = load_state(paths.TOPICS)
    topics[str(sid)]["thread_id"] = new_thread
    save_state(paths.TOPICS, topics)

    state = load_state(paths.STATE)
    new_state = remove_sid(state, sid)
    removed = len(state) - len(new_state)
    try:
        save_state(paths.STATE, new_state)
    except OSError:
        save_state(paths.TOPICS, old_topics)
        raise

    print(f"tópico novo: {new_thread}")
    print(f"estado removido: {removed} bloco(s)")
    return 0
