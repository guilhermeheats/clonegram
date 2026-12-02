import importlib

from tgclone import config


def test_int_env(monkeypatch):
    monkeypatch.setenv("TGCLONE_SOURCE_ID", "123")
    monkeypatch.setenv("TGCLONE_DEST_ID", "abc")
    importlib.reload(config)
    assert config.source_id() == 123
    assert config.dest_id() == 0


def test_require(monkeypatch):
    monkeypatch.delenv("TGCLONE_SOURCE_ID", raising=False)
    importlib.reload(config)
    try:
        config.require("TGCLONE_SOURCE_ID", config.source_id())
    except SystemExit as exc:
        assert "TGCLONE_SOURCE_ID" in str(exc)
    else:
        raise AssertionError("deveria falhar sem o id")
