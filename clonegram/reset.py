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
        print(f"error: sid {sid} has no thread in destination")
        return 1

    title = info.get("title", "")
    thread = info["thread_id"]
    print(f"topic: {title}")
    print(f"sid:    {sid} (current thread {thread})")
    print("warning: the worker will be paused; the current block may be redone")

    if not assume_yes:
        answer = input("delete and recreate the topic and redo ALL blocks? [y/N] ")
        if answer.strip().lower() not in ("y", "yes"):
            print("canceled")
            return 0

    bot = Bot.from_file(_token_file(), config.chat_id())
    deleted = bot.delete_topic(thread)
    if not deleted.get("ok"):
        print(f"warning: delete failed ({deleted.get('description')})")
        if not force:
            print("error: aborting; use --force to recreate anyway")
            return 1

    created = bot.create_topic(title)
    if not created.get("ok"):
        print(f"error: create failed ({created.get('description')})")
        if deleted.get("ok"):
            topics.pop(str(sid), None)
            save_state(paths.TOPICS, topics)
            state = load_state(paths.STATE)
            save_state(paths.STATE, remove_sid(state, sid))
            print("mapping/state removed; run bootstrap to recreate the topic")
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

    print(f"new topic: {new_thread}")
    print(f"state removed: {removed} block(s)")
    return 0
