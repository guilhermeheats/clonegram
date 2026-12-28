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


def _wire_prompt(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(repair.config, "require", lambda name, value: value or "1")
    monkeypatch.setattr(
        repair.verify,
        "collect",
        lambda sid: _data([], missing=[11]),
    )
    monkeypatch.setattr(repair.verify, "report", lambda data: 0)
    monkeypatch.setattr(
        repair,
        "forward",
        lambda *args, **kwargs: calls.append(args) or (0, False, False),
    )
    monkeypatch.setattr(repair.paths, "TMP_DISK", str(tmp_path / "tmp"))
    monkeypatch.setattr(repair.paths, "LOG_DIR", str(tmp_path / "logs"))
    return calls


def test_repair_prompt_accepts_english_yes(monkeypatch, tmp_path, capsys):
    calls = _wire_prompt(monkeypatch, tmp_path)
    prompts = []
    monkeypatch.setattr(
        "builtins.input", lambda prompt: prompts.append(prompt) or "YES"
    )
    assert repair.run(1) == 0
    out = capsys.readouterr().out
    assert "expected=0 found=0 missing=1 extra=0" in out
    assert "resent=1/1 failures=0" in out
    assert len(calls) == 1
    assert prompts and "[y/N]" in prompts[0]


def test_repair_prompt_rejects_legacy_and_no(monkeypatch, tmp_path):
    for answer in ("n", "no", "s", "sim", "não", "nao"):
        calls = _wire_prompt(monkeypatch, tmp_path)
        monkeypatch.setattr("builtins.input", lambda _prompt, answer=answer: answer)
        assert repair.run(1) == 0
        assert calls == []
