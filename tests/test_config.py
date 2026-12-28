import importlib
import os

from clonegram import config


def test_int_env(monkeypatch):
    monkeypatch.setenv("CLONEGRAM_SOURCE_ID", "123")
    monkeypatch.setenv("CLONEGRAM_DEST_ID", "abc")
    importlib.reload(config)
    assert config.source_id() == 123
    assert config.dest_id() == 0


def test_part_timeout_default_and_invalid(monkeypatch):
    monkeypatch.delenv("CLONEGRAM_PART_TIMEOUT", raising=False)
    assert config.part_timeout() == 3 * 3600
    monkeypatch.setenv("CLONEGRAM_PART_TIMEOUT", "60")
    assert config.part_timeout() == 60
    for raw in ("0", "-5", "abc"):
        monkeypatch.setenv("CLONEGRAM_PART_TIMEOUT", raw)
        assert config.part_timeout() == 3 * 3600


def test_require(monkeypatch):
    monkeypatch.delenv("CLONEGRAM_SOURCE_ID", raising=False)
    importlib.reload(config)
    try:
        config.require("CLONEGRAM_SOURCE_ID", config.source_id())
    except SystemExit as exc:
        assert "CLONEGRAM_SOURCE_ID" in str(exc)
    else:
        raise AssertionError("should fail without the id")


def test_update_env_preserves_unknown_keys(tmp_path):
    path = tmp_path / "env"
    path.write_text(
        "# ids\nCLONEGRAM_SOURCE_ID=1\nCLONEGRAM_TDL_THREADS=4\n", encoding="utf-8"
    )
    config.update_env(
        {"CLONEGRAM_TDL_THREADS": "8", "CLONEGRAM_TDL_POOL": "16"}, path=str(path)
    )
    text = path.read_text(encoding="utf-8")
    assert "# ids" in text
    assert "CLONEGRAM_SOURCE_ID=1" in text
    assert "CLONEGRAM_TDL_THREADS=8" in text
    assert "CLONEGRAM_TDL_POOL=16" in text
    assert (path.stat().st_mode & 0o777) == 0o600


def test_update_env_removes_keys(tmp_path):
    path = tmp_path / "env"
    path.write_text(
        "CLONEGRAM_SOURCE_ID=1\nCLONEGRAM_TDL_THREADS=8\n", encoding="utf-8"
    )
    config.update_env({}, remove=("CLONEGRAM_TDL_THREADS",), path=str(path))
    text = path.read_text(encoding="utf-8")
    assert "CLONEGRAM_SOURCE_ID=1" in text
    assert "CLONEGRAM_TDL_THREADS" not in text


def test_load_env_file_ignores_non_clonegram_keys(tmp_path, monkeypatch):
    path = tmp_path / "env"
    path.write_text(
        "CLONEGRAM_SOURCE_ID=123\n"
        "PATH=/evil\n"
        "PYTHONPATH=/evil\n"
        "LD_PRELOAD=/evil.so\n"
        "HTTPS_PROXY=http://evil\n",
        encoding="utf-8",
    )
    for key in (
        "CLONEGRAM_SOURCE_ID",
        "PATH",
        "PYTHONPATH",
        "LD_PRELOAD",
        "HTTPS_PROXY",
    ):
        monkeypatch.delenv(key, raising=False)
    config.load_env_file(str(path))
    assert os.environ["CLONEGRAM_SOURCE_ID"] == "123"
    for key in ("PATH", "PYTHONPATH", "LD_PRELOAD", "HTTPS_PROXY"):
        assert key not in os.environ


def test_load_env_file_preserves_runtime_env_without_unit_marker(tmp_path, monkeypatch):
    path = tmp_path / "env"
    path.write_text(
        "CLONEGRAM_DIR=/host/data\nCLONEGRAM_TMP_MODE=auto\nCLONEGRAM_UNIT_ENV=1\n",
        encoding="utf-8",
    )
    monkeypatch.delenv(config.UNIT_ENV_MARKER, raising=False)
    monkeypatch.setenv("CLONEGRAM_DIR", "/data")
    monkeypatch.setenv("CLONEGRAM_TMP_MODE", "disk")
    config.load_env_file(str(path))
    assert os.environ["CLONEGRAM_DIR"] == "/data"
    assert os.environ["CLONEGRAM_TMP_MODE"] == "disk"
    assert config.UNIT_ENV_MARKER not in os.environ


def test_load_env_file_overrides_unit_defaults_with_marker(tmp_path, monkeypatch):
    path = tmp_path / "env"
    path.write_text(
        "CLONEGRAM_DIR=/custom\nCLONEGRAM_TMP_MODE=disk\nCLONEGRAM_UNIT_ENV=0\n",
        encoding="utf-8",
    )
    monkeypatch.setenv(config.UNIT_ENV_MARKER, "1")
    monkeypatch.setenv("CLONEGRAM_DIR", "/unit-default")
    monkeypatch.setenv("CLONEGRAM_TMP_MODE", "auto")
    config.load_env_file(str(path))
    assert os.environ["CLONEGRAM_DIR"] == "/custom"
    assert os.environ["CLONEGRAM_TMP_MODE"] == "disk"
    assert os.environ[config.UNIT_ENV_MARKER] == "1"
