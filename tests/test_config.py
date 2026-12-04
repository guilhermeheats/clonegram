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


def test_update_env_preserves_unknown_keys(tmp_path):
    path = tmp_path / "env"
    path.write_text(
        "# ids\nTGCLONE_SOURCE_ID=1\nTGCLONE_TDL_THREADS=4\n", encoding="utf-8"
    )
    config.update_env(
        {"TGCLONE_TDL_THREADS": "8", "TGCLONE_TDL_POOL": "16"}, path=str(path)
    )
    text = path.read_text(encoding="utf-8")
    assert "# ids" in text
    assert "TGCLONE_SOURCE_ID=1" in text
    assert "TGCLONE_TDL_THREADS=8" in text
    assert "TGCLONE_TDL_POOL=16" in text
    assert (path.stat().st_mode & 0o777) == 0o600


def test_update_env_removes_keys(tmp_path):
    path = tmp_path / "env"
    path.write_text("TGCLONE_SOURCE_ID=1\nTGCLONE_TDL_THREADS=8\n", encoding="utf-8")
    config.update_env({}, remove=("TGCLONE_TDL_THREADS",), path=str(path))
    text = path.read_text(encoding="utf-8")
    assert "TGCLONE_SOURCE_ID=1" in text
    assert "TGCLONE_TDL_THREADS" not in text
