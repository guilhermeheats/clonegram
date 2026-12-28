import copy

from clonegram import reset


class FakeBot:
    def __init__(self, delete_ok=True, create_ok=True):
        self.delete_ok = delete_ok
        self.create_ok = create_ok
        self.created = []

    def delete_topic(self, thread):
        return {
            "ok": self.delete_ok,
            "description": "delete failed" if not self.delete_ok else "ok",
        }

    def create_topic(self, title):
        self.created.append(title)
        if not self.create_ok:
            return {"ok": False, "description": "create failed"}
        return {"ok": True, "result": {"message_thread_id": 99}}


def _wire(monkeypatch, delete_ok=True, create_ok=True):
    store = {
        "topics": {"7": {"title": "T", "thread_id": 10, "source_topic": 7}},
        "state": {"7:001.json": {"status": "done"}, "8:001.json": {"status": "done"}},
    }
    bot = FakeBot(delete_ok, create_ok)
    monkeypatch.setattr(reset.paths, "TOPICS", "topics")
    monkeypatch.setattr(reset.paths, "STATE", "state")
    monkeypatch.setattr(reset, "load_state", lambda path: copy.deepcopy(store[path]))
    monkeypatch.setattr(
        reset, "save_state", lambda path, data: store.__setitem__(path, data)
    )
    monkeypatch.setattr(reset.Bot, "from_file", staticmethod(lambda path, chat: bot))
    return store, bot


def test_reset_aborts_if_delete_fails(monkeypatch):
    store, bot = _wire(monkeypatch, delete_ok=False)
    assert reset.run(7, assume_yes=True) == 1
    assert bot.created == []
    assert store["topics"]["7"]["thread_id"] == 10
    assert store["state"]["7:001.json"]["status"] == "done"


def test_reset_force_recreates_after_delete_failure(monkeypatch):
    store, bot = _wire(monkeypatch, delete_ok=False, create_ok=True)
    assert reset.run(7, assume_yes=True, force=True) == 0
    assert bot.created == ["T"]
    assert store["topics"]["7"]["thread_id"] == 99
    assert "7:001.json" not in store["state"]


def test_reset_clears_mapping_if_create_fails(monkeypatch):
    store, bot = _wire(monkeypatch, delete_ok=True, create_ok=False)
    assert reset.run(7, assume_yes=True) == 1
    assert bot.created == ["T"]
    assert "7" not in store["topics"]
    assert "7:001.json" not in store["state"]
    assert store["state"]["8:001.json"]["status"] == "done"


def test_reset_success_updates_mapping_and_state(monkeypatch):
    store, bot = _wire(monkeypatch)
    assert reset.run(7, assume_yes=True) == 0
    assert store["topics"]["7"]["thread_id"] == 99
    assert "7:001.json" not in store["state"]
    assert store["state"]["8:001.json"]["status"] == "done"


def test_reset_prompt_rejects_no_and_legacy(monkeypatch):
    for answer in ("n", "no", "s", "sim", "não", "nao"):
        store, bot = _wire(monkeypatch)
        monkeypatch.setattr(reset.config, "load_env_file", lambda: None)
        monkeypatch.setattr("builtins.input", lambda _prompt, answer=answer: answer)
        assert reset.run(7) == 0
        assert bot.created == []
        assert store["topics"]["7"]["thread_id"] == 10
        assert store["state"]["7:001.json"]["status"] == "done"


def test_reset_prompt_accepts_english_yes(monkeypatch):
    prompts = []
    for answer in ("y", "YES"):
        store, bot = _wire(monkeypatch)
        monkeypatch.setattr(reset.config, "load_env_file", lambda: None)
        monkeypatch.setattr(
            "builtins.input",
            lambda prompt, answer=answer: prompts.append(prompt) or answer,
        )
        assert reset.run(7) == 0
        assert bot.created == ["T"]
        assert store["topics"]["7"]["thread_id"] == 99
        assert "7:001.json" not in store["state"]
    assert prompts and all("[y/N]" in prompt for prompt in prompts)
