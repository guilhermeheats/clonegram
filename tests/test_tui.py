from tgclone import tui


def test_get_status_exposes_paused(monkeypatch):
    monkeypatch.setattr(
        tui,
        "collect_status",
        lambda: {
            "running": True,
            "paused": True,
            "pid": 1,
            "uptime": "1h",
            "sid": None,
            "part": None,
            "tmp": "",
            "done_parts": 0,
            "done_bytes": 0,
            "failed_parts": 0,
            "last": "",
        },
    )
    status = tui.get_status()
    assert status["paused"] is True


def test_deep_action_passes_yes(monkeypatch):
    seen = []
    monkeypatch.setattr(tui, "run_action", lambda win, title, argv: seen.append(argv))
    monkeypatch.setattr(tui, "confirm", lambda win, msg: True)
    monkeypatch.setattr(tui, "prompt_input", lambda win, label: "123")
    tui.run_selected(None, "deep")
    assert seen == [["deep-verify", "123", "-y"]]


def test_bootstrap_action_passes_split(monkeypatch):
    seen = []
    answers = iter(["2", "500"])
    monkeypatch.setattr(tui, "run_action", lambda win, title, argv: seen.append(argv))
    monkeypatch.setattr(tui, "confirm", lambda win, msg: True)
    monkeypatch.setattr(tui, "prompt_input", lambda win, label: next(answers))
    tui.run_selected(None, "bootstrap")
    assert seen == [["bootstrap", "--split", "--block-gb", "2", "--block-mb", "500"]]


def test_repair_action_does_not_force_extras(monkeypatch):
    seen = []
    answers = iter([True, False])
    monkeypatch.setattr(tui, "run_action", lambda win, title, argv: seen.append(argv))
    monkeypatch.setattr(tui, "confirm", lambda win, msg: next(answers))
    monkeypatch.setattr(tui, "prompt_input", lambda win, label: "42")
    tui.run_selected(None, "repair")
    assert seen == [["repair-topic", "42", "-y"]]


def test_repair_action_can_force_extras(monkeypatch):
    seen = []
    answers = iter([True, True])
    monkeypatch.setattr(tui, "run_action", lambda win, title, argv: seen.append(argv))
    monkeypatch.setattr(tui, "confirm", lambda win, msg: next(answers))
    monkeypatch.setattr(tui, "prompt_input", lambda win, label: "42")
    tui.run_selected(None, "repair")
    assert seen == [["repair-topic", "42", "-y", "--force-extras"]]


def test_verify_action_passes_sid(monkeypatch):
    seen = []
    monkeypatch.setattr(tui, "run_action", lambda win, title, argv: seen.append(argv))
    monkeypatch.setattr(tui, "prompt_input", lambda win, label: "42")
    tui.run_selected(None, "verify")
    assert seen == [["verify-topic", "42"]]
