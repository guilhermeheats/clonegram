from clonegram.topics import create, normalize


class FakeBot:
    def __init__(self):
        self.calls = []

    def create_topic(self, name):
        self.calls.append(name)
        return {"ok": True, "result": {"message_thread_id": 10 + len(self.calls)}}


def test_normalize():
    assert normalize("\u3164\u200b", "fallback") == "fallback"
    assert normalize("  A  ", "x") == "A"
    assert normalize("x" * 200, "y") == "x" * 128


def test_create_reports_failures(tmp_path):
    class FailBot:
        def create_topic(self, name):
            return {"ok": False, "description": "boom"}

    manifest = {"topics": [{"source_topic": 10, "title": "A", "count": 1}]}
    state, failures = create(FailBot(), manifest, str(tmp_path / "dest.json"), delay=0)
    assert state == {}
    assert failures == [{"sid": 10, "title": "A", "error": "boom"}]


def test_create(tmp_path):
    manifest = {
        "topics": [
            {"source_topic": 10, "title": "A", "count": 2},
            {"source_topic": 11, "title": "\u3164", "count": 1},
        ]
    }
    bot = FakeBot()
    state, failures = create(bot, manifest, str(tmp_path / "dest.json"), delay=0)
    assert state["10"]["thread_id"] == 11
    assert state["11"]["thread_id"] == 12
    assert state["11"]["title"] == "Tópico 2"
    assert bot.calls == ["A", "Tópico 2"]
    assert failures == []
