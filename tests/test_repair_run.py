from clonegram import repair


class FakeBot:
    def __init__(self):
        self.deleted = []

    def delete_messages(self, ids, chat_id=None):
        self.deleted.append(list(ids))
        return {"ok": True}


def _data(extra, missing=None):
    return {
        "pending": 0,
        "expected": [],
        "found": [],
        "missing": missing or [],
        "extra": extra,
        "thread": 7,
    }


def _wire(monkeypatch, extra, missing=None):
    monkeypatch.setattr(repair.config, "require", lambda name, value: value or "1")
    monkeypatch.setattr(repair.verify, "collect", lambda sid: _data(extra, missing))
    monkeypatch.setattr(repair.verify, "report", lambda data: 2)
    bot = FakeBot()
    monkeypatch.setattr(repair.Bot, "from_file", staticmethod(lambda path, chat: bot))
    return bot


def test_repair_keeps_extras_without_force(monkeypatch):
    bot = _wire(monkeypatch, [1, 2])
    assert repair.run(1, assume_yes=True) == 2
    assert bot.deleted == []


def test_repair_deletes_extras_with_force(monkeypatch):
    bot = _wire(monkeypatch, [1, 2])
    assert repair.run(1, assume_yes=True, force_extras=True) == 2
    assert bot.deleted == [[1, 2]]
