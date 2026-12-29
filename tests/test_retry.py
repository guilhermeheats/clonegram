import json

from clonegram import paths, retry


def _setup(tmp_path, monkeypatch, records):
    logs = tmp_path / "logs"
    logs.mkdir()
    state_path = tmp_path / "state.json"
    state_path.write_text(json.dumps(records), encoding="utf-8")
    monkeypatch.setattr(paths, "STATE", str(state_path))
    monkeypatch.setattr(paths, "LOG_DIR", str(logs))
    monkeypatch.setattr(paths, "PAUSE", str(tmp_path / "pause"))
    monkeypatch.setattr(paths, "PAUSED", str(tmp_path / "paused"))
    return state_path, logs


def _record(sid, part, status="failed", attempts=6):
    return {
        "status": status,
        "attempts": attempts,
        "sid": sid,
        "part": part,
    }


def test_retry_auth_resets_only_auth_failures(tmp_path, monkeypatch, capsys):
    state_path, logs = _setup(
        tmp_path,
        monkeypatch,
        {
            "1:001.json": _record(1, 1),
            "1:002.json": _record(1, 2),
            "1:003.json": _record(1, 3, status="done", attempts=1),
            "1:004.json": _record(1, 4, attempts=5),
        },
    )
    (logs / "1-1.log").write_text(
        "Error: not authorized. please login\n", encoding="utf-8"
    )
    (logs / "1-2.log").write_text("Error: timeout\n", encoding="utf-8")
    (logs / "1-3.log").write_text("Error: not authorized\n", encoding="utf-8")

    monkeypatch.setattr(retry.service, "pause_and_wait", lambda: False)
    assert retry.run(assume_yes=True) == 0

    saved = json.loads(state_path.read_text(encoding="utf-8"))
    assert saved["1:001.json"]["attempts"] == 0
    assert saved["1:002.json"]["attempts"] == 6
    assert saved["1:003.json"]["attempts"] == 1
    assert saved["1:004.json"]["attempts"] == 5
    assert "attempts reset: 1" in capsys.readouterr().out


def test_retry_auth_reads_compressed_block_log(tmp_path, monkeypatch):
    import gzip

    _state_path, logs = _setup(tmp_path, monkeypatch, {"1:001.json": _record(1, 1)})
    with gzip.open(logs / "1-1.log.gz", "wb") as handle:
        handle.write(b"Error: not authorized. please login\n")
    assert retry.auth_failed_keys({"1:001.json": _record(1, 1)}) == ["1:001.json"]


def test_retry_auth_ignores_invalid_sid_part_paths(tmp_path, monkeypatch):
    _state_path, _logs = _setup(
        tmp_path,
        monkeypatch,
        {"bad": _record("../outside", 1)},
    )
    outside = tmp_path / "outside-1.log"
    outside.write_text("Error: not authorized\n", encoding="utf-8")
    assert retry.auth_failed_keys({"bad": _record("../outside", 1)}) == []
    assert retry.auth_failed_keys({"bad": _record("²", 1)}) == []


def test_retry_auth_ignores_symlink_log(tmp_path, monkeypatch):
    _state_path, logs = _setup(
        tmp_path,
        monkeypatch,
        {"1:001.json": _record(1, 1)},
    )
    outside = tmp_path / "outside.log"
    outside.write_text("Error: not authorized\n", encoding="utf-8")
    import os as _os

    _os.symlink(outside, logs / "1-1.log")
    assert retry.auth_failed_keys({"1:001.json": _record(1, 1)}) == []


def test_retry_auth_dry_run_does_not_write_or_pause(tmp_path, monkeypatch):
    state_path, logs = _setup(tmp_path, monkeypatch, {"1:001.json": _record(1, 1)})
    (logs / "1-1.log").write_text("Error: not authorized\n", encoding="utf-8")
    calls = []
    monkeypatch.setattr(
        retry.service, "pause_and_wait", lambda: calls.append("pause") or False
    )

    assert retry.run(dry_run=True) == 0
    assert calls == []
    saved = json.loads(state_path.read_text(encoding="utf-8"))
    assert saved["1:001.json"]["attempts"] == 6


def test_retry_auth_resumes_after_pause(tmp_path, monkeypatch):
    state_path, logs = _setup(tmp_path, monkeypatch, {"1:001.json": _record(1, 1)})
    (logs / "1-1.log").write_text("Error: not authorized\n", encoding="utf-8")
    calls = []
    monkeypatch.setattr(
        retry.service, "pause_and_wait", lambda: calls.append("pause") or True
    )
    monkeypatch.setattr(retry.service, "resume", lambda: calls.append("resume"))

    assert retry.run(assume_yes=True) == 0
    assert calls == ["pause", "resume"]
    saved = json.loads(state_path.read_text(encoding="utf-8"))
    assert saved["1:001.json"]["attempts"] == 0


def test_retry_auth_timeout_clears_pause(tmp_path, monkeypatch, capsys):
    _setup(tmp_path, monkeypatch, {"1:001.json": _record(1, 1)})
    (tmp_path / "logs" / "1-1.log").write_text(
        "Error: not authorized\n", encoding="utf-8"
    )
    calls = []
    monkeypatch.setattr(
        retry.service,
        "pause_and_wait",
        lambda: (_ for _ in ()).throw(TimeoutError("timeout retry")),
    )
    monkeypatch.setattr(retry.service, "resume", lambda: calls.append("resume"))
    assert retry.run(assume_yes=True) == 1
    assert calls == ["resume"]
    assert "timeout retry" in capsys.readouterr().err


def test_retry_auth_interrupt_clears_pending_pause(tmp_path, monkeypatch, capsys):
    _setup(tmp_path, monkeypatch, {"1:001.json": _record(1, 1)})
    (tmp_path / "logs" / "1-1.log").write_text(
        "Error: not authorized\n", encoding="utf-8"
    )
    calls = []
    monkeypatch.setattr(
        retry.service,
        "pause_and_wait",
        lambda: (_ for _ in ()).throw(KeyboardInterrupt()),
    )
    monkeypatch.setattr(retry.service, "resume", lambda: calls.append("resume"))
    assert retry.run(assume_yes=True) == 130
    assert calls == ["resume"]
    assert "canceled" in capsys.readouterr().err


def test_retry_auth_preserves_existing_pause_on_timeout(tmp_path, monkeypatch, capsys):
    _setup(tmp_path, monkeypatch, {"1:001.json": _record(1, 1)})
    (tmp_path / "logs" / "1-1.log").write_text(
        "Error: not authorized\n", encoding="utf-8"
    )
    (tmp_path / "pause").write_text("", encoding="utf-8")
    calls = []
    monkeypatch.setattr(
        retry.service,
        "pause_and_wait",
        lambda: (_ for _ in ()).throw(TimeoutError("timeout retry")),
    )
    monkeypatch.setattr(retry.service, "resume", lambda: calls.append("resume"))
    assert retry.run(assume_yes=True) == 1
    assert calls == []
    assert "timeout retry" in capsys.readouterr().err

    monkeypatch.setattr(
        retry.service,
        "pause_and_wait",
        lambda: (_ for _ in ()).throw(KeyboardInterrupt()),
    )
    assert retry.run(assume_yes=True) == 130
    assert calls == []
    assert "canceled" in capsys.readouterr().err


def test_retry_auth_keeps_existing_pause(tmp_path, monkeypatch):
    _, logs = _setup(tmp_path, monkeypatch, {"1:001.json": _record(1, 1)})
    (logs / "1-1.log").write_text("Error: not authorized\n", encoding="utf-8")
    (tmp_path / "pause").write_text("", encoding="utf-8")
    calls = []
    monkeypatch.setattr(
        retry.service, "pause_and_wait", lambda: calls.append("pause") or True
    )
    monkeypatch.setattr(retry.service, "resume", lambda: calls.append("resume"))

    assert retry.run(assume_yes=True) == 0
    assert calls == ["pause"]


def test_retry_auth_without_auth_failures(tmp_path, monkeypatch, capsys):
    _setup(tmp_path, monkeypatch, {"1:001.json": _record(1, 1)})
    calls = []
    monkeypatch.setattr(
        retry.service, "pause_and_wait", lambda: calls.append("pause") or False
    )

    assert retry.run(assume_yes=True) == 0
    assert calls == []
    assert "nothing to reset" in capsys.readouterr().out


def test_retry_auth_user_declines(tmp_path, monkeypatch):
    state_path, logs = _setup(tmp_path, monkeypatch, {"1:001.json": _record(1, 1)})
    (logs / "1-1.log").write_text("Error: not authorized\n", encoding="utf-8")
    calls = []
    monkeypatch.setattr(
        retry.service, "pause_and_wait", lambda: calls.append("pause") or False
    )
    monkeypatch.setattr("builtins.input", lambda _prompt: "n")

    assert retry.run() == 0
    assert calls == []
    saved = json.loads(state_path.read_text(encoding="utf-8"))
    assert saved["1:001.json"]["attempts"] == 6


def test_retry_auth_legacy_answers_are_rejected(tmp_path, monkeypatch, capsys):
    for index, answer in enumerate(("s", "sim", "não", "nao")):
        base = tmp_path / f"case-{index}"
        base.mkdir()
        state_path, logs = _setup(base, monkeypatch, {"1:001.json": _record(1, 1)})
        (logs / "1-1.log").write_text("Error: not authorized\n", encoding="utf-8")
        calls = []
        monkeypatch.setattr(
            retry.service, "pause_and_wait", lambda: calls.append("pause") or False
        )
        monkeypatch.setattr("builtins.input", lambda _prompt, a=answer: a)

        assert retry.run() == 0
        assert calls == []
        assert "canceled" in capsys.readouterr().out
        saved = json.loads(state_path.read_text(encoding="utf-8"))
        assert saved["1:001.json"]["attempts"] == 6


def test_retry_auth_prompt_accepts_yes(tmp_path, monkeypatch):
    state_path, logs = _setup(tmp_path, monkeypatch, {"1:001.json": _record(1, 1)})
    (logs / "1-1.log").write_text("Error: not authorized\n", encoding="utf-8")
    calls = []
    prompts = []

    def answer(prompt):
        prompts.append(prompt)
        return "yes"

    monkeypatch.setattr(
        retry.service, "pause_and_wait", lambda: calls.append("pause") or True
    )
    monkeypatch.setattr(retry.service, "resume", lambda: calls.append("resume"))
    monkeypatch.setattr("builtins.input", answer)

    assert retry.run() == 0
    assert calls == ["pause", "resume"]
    assert prompts and "[y/N]" in prompts[0]
    saved = json.loads(state_path.read_text(encoding="utf-8"))
    assert saved["1:001.json"]["attempts"] == 0
