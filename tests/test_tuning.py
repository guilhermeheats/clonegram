import pytest

from clonegram import tuning


def test_defaults():
    values, problems = tuning.effective({})
    assert values == {"threads": 16, "pool": 16, "delay": "200ms", "limit": 2}
    assert problems == []


def test_env_override():
    values, problems = tuning.effective(
        {
            "CLONEGRAM_TDL_THREADS": "8",
            "CLONEGRAM_TDL_POOL": "32",
            "CLONEGRAM_TDL_DELAY": "1s",
            "CLONEGRAM_TDL_LIMIT": "4",
        }
    )
    assert values == {"threads": 8, "pool": 32, "delay": "1s", "limit": 4}
    assert problems == []


def test_invalid_falls_back_per_key():
    values, problems = tuning.effective(
        {"CLONEGRAM_TDL_THREADS": "99", "CLONEGRAM_TDL_DELAY": "abc"}
    )
    assert values["threads"] == 16
    assert values["delay"] == "200ms"
    assert len(problems) == 2


@pytest.mark.parametrize(
    "values",
    [
        {"threads": 0},
        {"threads": 17},
        {"pool": 65},
        {"limit": 9},
        {"delay": "abc"},
        {"delay": "200"},
    ],
)
def test_validate_rejects_invalid(values):
    with pytest.raises(tuning.TuningError):
        tuning.validate(values)


def test_label():
    values = {"threads": 16, "pool": 16, "delay": "200ms", "limit": 2}
    assert tuning.label(values) == "16/16/200ms/2"


def test_write_file_preserves_other_keys_and_comments(tmp_path):
    env = tmp_path / "env"
    env.write_text(
        "# ids\nCLONEGRAM_SOURCE_ID=1\nCLONEGRAM_TDL_THREADS=4\n", encoding="utf-8"
    )
    tuning.write_file(
        {"threads": 8, "pool": 16, "delay": "1s", "limit": 2}, path=str(env)
    )
    text = env.read_text(encoding="utf-8")
    assert "# ids" in text
    assert "CLONEGRAM_SOURCE_ID=1" in text
    assert "CLONEGRAM_TDL_THREADS=8" in text
    assert "CLONEGRAM_TDL_POOL=16" in text
    assert "CLONEGRAM_TDL_DELAY=1s" in text
    assert "CLONEGRAM_TDL_LIMIT=2" in text
    assert text.count("CLONEGRAM_TDL_THREADS") == 1
    assert (env.stat().st_mode & 0o777) == 0o600


def test_reset_removes_only_tuning_keys(tmp_path):
    env = tmp_path / "env"
    env.write_text(
        "CLONEGRAM_SOURCE_ID=1\nCLONEGRAM_TDL_THREADS=8\nCLONEGRAM_TDL_POOL=8\n",
        encoding="utf-8",
    )
    tuning.reset_file(path=str(env))
    text = env.read_text(encoding="utf-8")
    assert "CLONEGRAM_SOURCE_ID=1" in text
    assert "CLONEGRAM_TDL_" not in text


def test_file_values_reads_only_tuning(tmp_path):
    env = tmp_path / "env"
    env.write_text("CLONEGRAM_SOURCE_ID=1\nCLONEGRAM_TDL_THREADS=8\n", encoding="utf-8")
    assert tuning.file_values(path=str(env)) == {"CLONEGRAM_TDL_THREADS": "8"}
