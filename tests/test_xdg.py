import errno
import fcntl
import json
import os
import stat
from types import SimpleNamespace

import pytest

from clonegram import (
    atomic,
    backup,
    config,
    install,
    paths,
    service,
    tui_config,
    xdg_migrate,
)


@pytest.fixture
def isolated_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    for name in (
        "XDG_CONFIG_HOME",
        "XDG_DATA_HOME",
        "XDG_STATE_HOME",
        "XDG_CACHE_HOME",
        "XDG_RUNTIME_DIR",
        "CLONEGRAM_DIR",
        "CLONEGRAM_ENV_FILE",
        "CLONEGRAM_BOT_TOKEN_FILE",
        "CLONEGRAM_TUI_FILE",
        "CLONEGRAM_BACKUP_FILE",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HOME", str(home))
    return home


def test_xdg_defaults_use_local_share_and_never_projects(isolated_home):
    assert paths.home_dir() == str(isolated_home)
    assert paths.config_home() == str(isolated_home / ".config")
    assert paths.data_home() == str(isolated_home / ".local" / "share")
    assert paths.state_home() == str(isolated_home / ".local" / "state")
    assert paths.cache_home() == str(isolated_home / ".cache")
    assert paths.resolve_data_dir() == str(
        isolated_home / ".local" / "share" / "clonegram"
    )
    assert paths.data_source() == "xdg"
    assert paths.backup_dir() == str(
        isolated_home / ".local" / "share" / "clonegram-backups"
    )
    assert paths.config_dir() == str(isolated_home / ".config" / "clonegram")
    assert not (isolated_home / "Projects").exists()


def test_xdg_env_requires_absolute_non_empty(isolated_home, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", "relative/config")
    monkeypatch.setenv("XDG_DATA_HOME", "")
    monkeypatch.setenv("XDG_STATE_HOME", "/tmp/xdg-state")
    monkeypatch.setenv("XDG_CACHE_HOME", "/tmp/xdg-cache")
    monkeypatch.setenv("XDG_RUNTIME_DIR", "/run/user/1234")
    assert paths.config_home() == str(isolated_home / ".config")
    assert paths.data_home() == str(isolated_home / ".local" / "share")
    assert paths.state_home() == "/tmp/xdg-state"
    assert paths.cache_home() == "/tmp/xdg-cache"
    assert paths.runtime_dir() == "/run/user/1234"

    monkeypatch.setenv("XDG_CONFIG_HOME", "/tmp/xdg-config")
    monkeypatch.setenv("XDG_DATA_HOME", "/tmp/xdg-data")
    assert paths.config_home() == "/tmp/xdg-config"
    assert paths.data_home() == "/tmp/xdg-data"
    assert paths.resolve_data_dir() == "/tmp/xdg-data/clonegram"
    assert paths.backup_dir() == "/tmp/xdg-data/clonegram-backups"
    monkeypatch.delenv("XDG_RUNTIME_DIR")
    assert paths.runtime_dir() == ""


def test_clonegram_dir_override_wins(isolated_home, monkeypatch):
    monkeypatch.setenv("CLONEGRAM_DIR", "/custom/data")
    monkeypatch.setenv("XDG_DATA_HOME", "/tmp/xdg-data")
    assert paths.resolve_data_dir() == "/custom/data"
    assert paths.data_source() == "override"


def test_legacy_data_fallback_only_when_markers_exist(isolated_home):
    legacy = isolated_home / "Projects" / "clonegram"
    legacy.mkdir(parents=True)
    # Empty checkout with no data markers is not treated as legacy data.
    assert paths.resolve_data_dir() == str(
        isolated_home / ".local" / "share" / "clonegram"
    )
    (legacy / "forward-state.json").write_text("{}", encoding="utf-8")
    assert paths.resolve_data_dir() == str(legacy)
    assert paths.data_source() == "legacy"
    assert paths.data_conflict() is False
    xdg = isolated_home / ".local" / "share" / "clonegram"
    xdg.mkdir(parents=True)
    (xdg / "parts2-manifest.json").write_text("[]", encoding="utf-8")
    assert paths.resolve_data_dir() == str(xdg)
    assert paths.data_conflict() is True


def test_config_fallback_and_overrides(isolated_home, monkeypatch):
    legacy = isolated_home / ".config" / "clonegram"
    xdg = isolated_home / "xdg-config" / "clonegram"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(isolated_home / "xdg-config"))
    assert paths.config_dir() == str(xdg)
    legacy.mkdir(parents=True)
    (legacy / "env").write_text("CLONEGRAM_SOURCE_ID=1\n", encoding="utf-8")
    assert paths.config_dir() == str(legacy)
    assert config.env_file_path() == str(legacy / "env")
    xdg.mkdir(parents=True)
    (xdg / "env").write_text("CLONEGRAM_SOURCE_ID=2\n", encoding="utf-8")
    assert paths.config_dir() == str(xdg)
    assert config.env_file_path() == str(xdg / "env")
    monkeypatch.setenv("CLONEGRAM_ENV_FILE", "/tmp/custom-env")
    monkeypatch.setenv("CLONEGRAM_BOT_TOKEN_FILE", "/tmp/custom-token")
    monkeypatch.setenv("CLONEGRAM_TUI_FILE", "/tmp/custom-tui.json")
    assert config.env_file_path() == "/tmp/custom-env"
    assert paths.bot_token() == "/tmp/custom-token"
    assert tui_config.config_path() == "/tmp/custom-tui.json"


def test_default_backup_path_uses_xdg_data():
    assert backup.DEFAULT_DIR.endswith("clonegram-backups")
    assert "Projects" not in backup.DEFAULT_DIR


def _make_legacy(isolated_home):
    legacy = isolated_home / "Projects" / "clonegram"
    legacy.mkdir(parents=True)
    # Source files that must never be touched by migration.
    (legacy / "clonegram.sh").write_text("#!/bin/sh\n", encoding="utf-8")
    (legacy / "clonegram").mkdir()
    (legacy / "clonegram" / "__init__.py").write_text("", encoding="utf-8")
    (legacy / ".git").mkdir()
    (legacy / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    # Data files/dirs.
    (legacy / "parts2-manifest.json").write_text("[]", encoding="utf-8")
    (legacy / "forward-state.json").write_text("{}", encoding="utf-8")
    (legacy / "full-raw.json").write_text('{"messages": []}', encoding="utf-8")
    parts = legacy / "parts2" / "1"
    parts.mkdir(parents=True)
    (parts / "001.json").write_text('{"id": 1}', encoding="utf-8")
    logs = legacy / "forward-logs"
    logs.mkdir()
    (logs / "1-1.log").write_text("info\n", encoding="utf-8")
    (legacy / "worker.pid").write_text("123\n", encoding="utf-8")
    (legacy / "pause").write_text("", encoding="utf-8")
    legacy_config = isolated_home / ".config" / "clonegram"
    legacy_config.mkdir(parents=True)
    env_file = legacy_config / "env"
    env_file.write_text(
        f"CLONEGRAM_SOURCE_ID=1\nCLONEGRAM_DIR={legacy}\n", encoding="utf-8"
    )
    os.chmod(env_file, 0o600)
    token = legacy_config / "bot.token"
    token.write_text("secret", encoding="utf-8")
    os.chmod(token, 0o600)
    (legacy_config / "tui.json").write_text("{}", encoding="utf-8")
    unit_dir = isolated_home / ".config" / "systemd" / "user"
    unit_dir.mkdir(parents=True)
    unit = unit_dir / "clonegram.service"
    unit.write_text(
        f"WorkingDirectory={legacy}\n"
        f"Environment=CLONEGRAM_DIR={legacy}\n"
        f"StandardOutput=append:{legacy}/forward-run.log\n",
        encoding="utf-8",
    )
    return legacy, legacy_config, env_file, unit


def test_migrate_xdg_dry_run_and_real_move_preserve_code(
    isolated_home, monkeypatch, capsys
):
    legacy, legacy_config, env_file, unit = _make_legacy(isolated_home)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(isolated_home / "xdg-config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(isolated_home / "xdg-data"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(isolated_home / "xdg-cache"))
    monkeypatch.setattr(xdg_migrate, "_worker_running", lambda: False)
    reloads = []
    monkeypatch.setattr(
        xdg_migrate,
        "_daemon_reload",
        lambda: reloads.append(True) or (True, ""),
    )

    assert xdg_migrate.run(dry_run=True, assume_yes=True) == 0
    out = capsys.readouterr().out
    assert "would migrate" in out.lower() or "dry" in out.lower()
    # Dry-run must not move or modify anything.
    assert (legacy / "parts2-manifest.json").exists()
    assert env_file.exists()
    assert "CLONEGRAM_DIR=" in env_file.read_text(encoding="utf-8")
    assert not (isolated_home / "xdg-data" / "clonegram").exists()

    assert xdg_migrate.run(assume_yes=True) == 0
    data = isolated_home / "xdg-data" / "clonegram"
    config = isolated_home / "xdg-config" / "clonegram"
    assert (data / "parts2-manifest.json").is_file()
    assert (data / "forward-state.json").is_file()
    assert (data / "full-raw.json").is_file()
    assert (data / "parts2" / "1" / "001.json").is_file()
    assert (data / "forward-logs" / "1-1.log").is_file()
    assert (data / "worker.pid").is_file()
    assert (data / "pause").is_file()
    assert (config / "env").is_file()
    assert (config / "bot.token").read_text(encoding="utf-8") == "secret"
    assert stat.S_IMODE((config / "bot.token").stat().st_mode) == 0o600
    assert stat.S_IMODE((config / "env").stat().st_mode) == 0o600
    assert "CLONEGRAM_DIR=" not in (config / "env").read_text(encoding="utf-8")
    # Source code/repository in Projects remains untouched.
    assert (legacy / "clonegram.sh").is_file()
    assert (legacy / "clonegram" / "__init__.py").is_file()
    assert (legacy / ".git" / "HEAD").is_file()
    assert not (legacy / "parts2-manifest.json").exists()
    assert not (legacy / "parts2").exists()
    assert not (legacy / "full-raw.json").exists()
    # Unit moved to the XDG unit dir and updated while WorkingDirectory stays.
    moved_unit = isolated_home / "xdg-config" / "systemd" / "user" / "clonegram.service"
    assert moved_unit.is_file()
    assert not unit.exists()
    text = moved_unit.read_text(encoding="utf-8")
    assert f"WorkingDirectory={legacy}" in text
    assert f"Environment=CLONEGRAM_DIR={data}" in text
    assert f"StandardOutput=append:{data}/forward-run.log" in text
    assert reloads == [True]
    # Idempotent second run.
    assert xdg_migrate.run(assume_yes=True) == 0
    assert reloads == [True]


def test_migrate_xdg_keep_legacy_copies_without_removing_source(
    isolated_home, monkeypatch
):
    legacy, _legacy_config, _env_file, _unit = _make_legacy(isolated_home)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(isolated_home / "xdg-config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(isolated_home / "xdg-data"))
    monkeypatch.setattr(xdg_migrate, "_worker_running", lambda: False)
    monkeypatch.setattr(xdg_migrate, "_daemon_reload", lambda: (True, ""))
    assert xdg_migrate.run(assume_yes=True, keep_legacy=True) == 0
    data = isolated_home / "xdg-data" / "clonegram"
    assert (data / "parts2-manifest.json").is_file()
    assert (legacy / "parts2-manifest.json").is_file()
    assert (legacy / "clonegram.sh").is_file()


def test_migrate_xdg_refuses_conflict_and_running_worker(
    isolated_home, monkeypatch, capsys
):
    _legacy, _legacy_config, _env_file, _unit = _make_legacy(isolated_home)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(isolated_home / "xdg-config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(isolated_home / "xdg-data"))
    monkeypatch.setattr(xdg_migrate, "_worker_running", lambda: False)
    data = isolated_home / "xdg-data" / "clonegram"
    data.mkdir(parents=True)
    (data / "parts2-manifest.json").write_text("[]", encoding="utf-8")
    assert xdg_migrate.run(assume_yes=True) == 1
    assert "conflict" in capsys.readouterr().err.lower()

    data_clean = isolated_home / "xdg-data-2"
    monkeypatch.setenv("XDG_DATA_HOME", str(data_clean))
    monkeypatch.setattr(xdg_migrate, "_worker_running", lambda: True)
    assert xdg_migrate.run(assume_yes=True) == 1
    assert "worker" in capsys.readouterr().err.lower()


def test_install_creates_xdg_data_and_never_projects(
    isolated_home, monkeypatch, capsys
):
    home = isolated_home
    repo = home / "pkg" / "site-packages"
    repo.mkdir(parents=True)
    env_path = home / "xdg-config" / "clonegram" / "env"
    env_path.parent.mkdir(parents=True)
    env_path.write_text("CLONEGRAM_SOURCE_ID=1\n", encoding="utf-8")
    token_path = home / "xdg-config" / "clonegram" / "bot.token"
    token_path.write_text("token", encoding="utf-8")
    data = home / "xdg-data" / "clonegram"
    unit_dir = home / "xdg-config" / "systemd" / "user"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / "xdg-config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(home / "xdg-data"))
    monkeypatch.setattr(install, "HOME", str(home))
    monkeypatch.setattr(install, "REPO", str(repo))
    monkeypatch.setattr(install.paths, "BASE", str(data))
    monkeypatch.setattr(install.paths, "user_unit_dir", lambda: str(unit_dir))
    monkeypatch.setattr(install.config, "load_env_file", lambda: None)
    monkeypatch.setattr(install, "_deps", lambda: None)
    monkeypatch.setattr(install.config, "env_file_path", lambda: env_path)
    monkeypatch.setattr(install.paths, "BOT_TOKEN", str(token_path))
    monkeypatch.setattr(install.config, "chat_id", lambda: "-1003")
    monkeypatch.setattr(
        install, "_validate_bot", lambda chat: {"result": {"username": "bot"}}
    )
    monkeypatch.setattr(
        install,
        "_systemctl",
        lambda *args: SimpleNamespace(returncode=0, stdout="", stderr=""),
    )
    monkeypatch.setattr(install, "_unit_text", lambda *args: "unit")
    monkeypatch.setattr(install.alert, "install", lambda: 0)
    monkeypatch.setattr(service, "UNIT", service.UNIT)
    monkeypatch.delenv("USER", raising=False)
    monkeypatch.setenv("PATH", f"/usr/bin:{home}/.local/bin")
    assert install.run(alerts=False) == 0
    assert data.is_dir()
    assert stat.S_IMODE(data.stat().st_mode) == 0o700
    assert (unit_dir / "clonegram.service").is_file()
    assert not (home / "Projects").exists()


def _set_xdg(monkeypatch, home, cache=True):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / "xdg-config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(home / "xdg-data"))
    if cache:
        monkeypatch.setenv("XDG_CACHE_HOME", str(home / "xdg-cache"))


def test_empty_xdg_parts2_does_not_shadow_legacy(isolated_home):
    legacy = isolated_home / "Projects" / "clonegram"
    legacy.mkdir(parents=True)
    (legacy / "forward-state.json").write_text("{}", encoding="utf-8")
    xdg = isolated_home / ".local" / "share" / "clonegram"
    (xdg / "parts2").mkdir(parents=True)
    assert paths.has_xdg_data() is False
    assert paths.resolve_data_dir() == str(legacy)
    assert paths.data_source() == "legacy"
    (xdg / "parts2" / "1").mkdir()
    (xdg / "parts2" / "1" / "001.json").write_text("{}", encoding="utf-8")
    assert paths.has_xdg_data() is True
    assert paths.resolve_data_dir() == str(xdg)


def test_legacy_backup_default_and_migration(isolated_home, monkeypatch):
    legacy, legacy_config, _env_file, _unit = _make_legacy(isolated_home)
    legacy_backup = isolated_home / "Projects" / "Backups" / "clonegram-backup"
    legacy_backup.mkdir(parents=True)
    archived = legacy_backup / "clonegram-backup-20260101-000000.tar.gz"
    archived.write_bytes(b"x")
    assert paths.config_dir() == str(legacy_config)
    assert backup.load_settings()["dir"] == str(legacy_backup)
    _set_xdg(monkeypatch, isolated_home)
    monkeypatch.setattr(xdg_migrate, "_worker_running", lambda: False)
    monkeypatch.setattr(xdg_migrate, "_daemon_reload", lambda: (True, ""))
    assert xdg_migrate.run(assume_yes=True) == 0
    new_backup = isolated_home / "xdg-data" / "clonegram-backups"
    assert (new_backup / archived.name).read_bytes() == b"x"
    assert not legacy_backup.exists()


def test_migrate_xdg_cross_device_rollback_restores_legacy(
    isolated_home, monkeypatch, capsys
):
    legacy, legacy_config, env_file, unit = _make_legacy(isolated_home)
    _set_xdg(monkeypatch, isolated_home)
    monkeypatch.setattr(xdg_migrate, "_worker_running", lambda: False)
    real_replace = os.replace

    def fake_replace(src, dst):
        src_text = str(src)
        dst_text = str(dst)
        if src_text.startswith(str(legacy) + os.sep) and dst_text.startswith(
            str(isolated_home / "xdg-data" / "clonegram")
        ):
            raise OSError(errno.EXDEV, "cross-device link")
        return real_replace(src, dst)

    monkeypatch.setattr(xdg_migrate.os, "replace", fake_replace)

    def fail_unit(action):
        raise OSError("unit update failed")

    monkeypatch.setattr(xdg_migrate, "_update_unit", fail_unit)
    assert xdg_migrate.run(assume_yes=True) == 1
    assert "unit update failed" in capsys.readouterr().err
    data = isolated_home / "xdg-data" / "clonegram"
    for name in ("forward-state.json", "parts2-manifest.json", "full-raw.json"):
        assert (legacy / name).exists(), name
        assert not (data / name).exists(), name
    assert (legacy / "parts2" / "1" / "001.json").is_file()
    assert not (data / "parts2").exists()
    assert (legacy_config / "env").exists()
    assert not (isolated_home / "xdg-config" / "clonegram" / "env").exists()
    assert "CLONEGRAM_DIR=" in env_file.read_text(encoding="utf-8")
    assert "CLONEGRAM_DIR=" in unit.read_text(encoding="utf-8")
    assert not (
        isolated_home / "xdg-config" / "systemd" / "user" / "clonegram.service"
    ).exists()
    assert not [p for p in isolated_home.rglob("*") if ".migrate-" in p.name]


def test_migrate_xdg_invalid_json_rolls_back(isolated_home, monkeypatch, capsys):
    legacy, _legacy_config, _env_file, _unit = _make_legacy(isolated_home)
    (legacy / "forward-state.json").write_text("{bad", encoding="utf-8")
    _set_xdg(monkeypatch, isolated_home)
    monkeypatch.setattr(xdg_migrate, "_worker_running", lambda: False)
    assert xdg_migrate.run(assume_yes=True) == 1
    assert "invalid JSON" in capsys.readouterr().err
    assert (legacy / "parts2-manifest.json").is_file()
    assert (legacy / "parts2" / "1" / "001.json").is_file()
    assert not (isolated_home / "xdg-data" / "clonegram").exists()
    assert (isolated_home / ".config" / "clonegram" / "env").is_file()


def test_migrate_xdg_permissions_overrides_and_custom_unit(isolated_home, monkeypatch):
    legacy, legacy_config, env_file, legacy_unit = _make_legacy(isolated_home)
    os.chmod(legacy_config / "env", 0o644)
    os.chmod(legacy_config / "bot.token", 0o644)
    env_file.write_text(
        f"CLONEGRAM_DIR={legacy}\n"
        "CLONEGRAM_DIR=/custom/keep\n"
        f"CLONEGRAM_BOT_TOKEN_FILE={legacy_config / 'bot.token'}\n"
        f"CLONEGRAM_TUI_FILE={legacy_config / 'tui.json'}\n"
        f"CLONEGRAM_BACKUP_FILE={legacy_config / 'backup.json'}\n"
        "CLONEGRAM_SOURCE_ID=1\n"
        "CLONEGRAM_UNIT=custom.service\n",
        encoding="utf-8",
    )
    os.chmod(env_file, 0o644)
    _set_xdg(monkeypatch, isolated_home)
    monkeypatch.setattr(xdg_migrate, "_worker_running", lambda: False)
    monkeypatch.setattr(xdg_migrate, "_daemon_reload", lambda: (True, ""))
    unit_dir = isolated_home / "xdg-config" / "systemd" / "user"
    unit_dir.mkdir(parents=True)
    custom = unit_dir / "custom.service"
    custom.write_text(
        f"[Service]\nWorkingDirectory={legacy}\n"
        f"Environment=CLONEGRAM_DIR={legacy}\n"
        f"Environment=CLONEGRAM_ENV_FILE={legacy_config / 'env'}\n"
        f"Environment=CLONEGRAM_BOT_TOKEN_FILE={legacy_config / 'bot.token'}\n"
        f"StandardOutput=append:{legacy}/forward-run.log\n",
        encoding="utf-8",
    )
    unrelated = unit_dir / "other.service"
    unrelated.write_text("[Service]\nExecStart=/bin/true\n", encoding="utf-8")
    legacy_unit_dir = legacy_unit.parent
    legacy_timer = legacy_unit_dir / "clonegram-backup.timer"
    legacy_timer.write_text(
        "[Timer]\nUnit=clonegram-backup.service\n", encoding="utf-8"
    )
    legacy_wants = legacy_unit_dir / "timers.target.wants"
    legacy_wants.mkdir()
    (legacy_wants / "clonegram-backup.timer").symlink_to("../clonegram-backup.timer")
    assert xdg_migrate.run(assume_yes=True) == 0
    data = isolated_home / "xdg-data" / "clonegram"
    config = isolated_home / "xdg-config" / "clonegram"
    assert stat.S_IMODE(config.stat().st_mode) == 0o700
    assert stat.S_IMODE(data.stat().st_mode) == 0o700
    assert stat.S_IMODE((config / "env").stat().st_mode) == 0o600
    assert stat.S_IMODE((config / "bot.token").stat().st_mode) == 0o600
    text = (config / "env").read_text(encoding="utf-8")
    assert "CLONEGRAM_SOURCE_ID=1" in text
    assert "CLONEGRAM_DIR=/custom/keep" in text
    assert f"CLONEGRAM_DIR={legacy}\n" not in text
    for key in (
        "CLONEGRAM_BOT_TOKEN_FILE=",
        "CLONEGRAM_TUI_FILE=",
        "CLONEGRAM_BACKUP_FILE=",
    ):
        assert key not in text
    assert "CLONEGRAM_UNIT=custom.service" in text
    unit_text = custom.read_text(encoding="utf-8")
    assert f"WorkingDirectory={legacy}" in unit_text
    assert f"Environment=CLONEGRAM_DIR={data}" in unit_text
    assert f"Environment=CLONEGRAM_ENV_FILE={config / 'env'}" in unit_text
    assert f"Environment=CLONEGRAM_BOT_TOKEN_FILE={config / 'bot.token'}" in unit_text
    assert f"StandardOutput=append:{data}/forward-run.log" in unit_text
    assert unrelated.read_text(encoding="utf-8") == "[Service]\nExecStart=/bin/true\n"
    moved = unit_dir / "clonegram.service"
    assert moved.is_file()
    assert not legacy_unit.exists()
    moved_text = moved.read_text(encoding="utf-8")
    assert f"Environment=CLONEGRAM_DIR={data}" in moved_text
    moved_timer = unit_dir / "clonegram-backup.timer"
    assert moved_timer.is_file()
    assert not legacy_timer.exists()
    moved_link = unit_dir / "timers.target.wants" / "clonegram-backup.timer"
    assert moved_link.is_symlink()
    assert os.readlink(moved_link) == "../clonegram-backup.timer"
    assert not (legacy_wants / "clonegram-backup.timer").exists()


def test_migrate_unit_update_escapes_percent(tmp_path):
    unit = tmp_path / "custom.service"
    old = "/legacy/base"
    unit.write_text(
        f"[Service]\nWorkingDirectory={old}\n"
        f"Environment=CLONEGRAM_DIR={old}\n"
        f"StandardOutput=append:{old}/forward-run.log\n",
        encoding="utf-8",
    )
    action = {
        "path": str(unit),
        "old": old,
        "new": "/xdg/data%20x",
        "mode": 0o644,
    }
    previous = xdg_migrate._update_unit(action)
    assert previous is not None
    text = unit.read_text(encoding="utf-8")
    assert f"WorkingDirectory={old}" in text
    assert "Environment=CLONEGRAM_DIR=/xdg/data%%20x" in text
    assert "StandardOutput=append:/xdg/data%%20x/forward-run.log" in text


def test_migrate_unit_quotes_env_with_spaces(tmp_path):
    unit = tmp_path / "custom.service"
    old = "/legacy path/base"
    new = "/xdg data com espaço"
    unit.write_text(
        f'[Service]\nEnvironment="CLONEGRAM_DIR={old}"\n',
        encoding="utf-8",
    )
    action = {
        "path": str(unit),
        "old": old,
        "new": new,
        "mode": 0o644,
    }
    assert xdg_migrate._update_unit(action) is not None
    text = unit.read_text(encoding="utf-8")
    assert 'Environment="CLONEGRAM_DIR=/xdg data com espaço"' in text


def test_migrate_xdg_rejects_control_char_in_target(isolated_home, monkeypatch, capsys):
    _make_legacy(isolated_home)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(isolated_home / "xdg-config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(isolated_home / "bad\npath"))
    monkeypatch.setattr(xdg_migrate, "_worker_running", lambda: False)
    assert xdg_migrate.run(assume_yes=True) == 2
    assert "control character" in capsys.readouterr().err.lower()


def test_migrate_xdg_rejects_symlink_entry(isolated_home, monkeypatch, capsys):
    legacy, _legacy_config, _env_file, _unit = _make_legacy(isolated_home)
    outside = isolated_home / "outside.txt"
    outside.write_text("secret", encoding="utf-8")
    (legacy / "worker.pid").unlink()
    (legacy / "worker.pid").symlink_to(outside)
    _set_xdg(monkeypatch, isolated_home)
    monkeypatch.setattr(xdg_migrate, "_worker_running", lambda: False)
    assert xdg_migrate.run(assume_yes=True) == 1
    assert "symbolic link" in capsys.readouterr().err.lower()
    assert outside.read_text(encoding="utf-8") == "secret"
    assert not (isolated_home / "xdg-data" / "clonegram" / "worker.pid").exists()
    assert (legacy / "parts2-manifest.json").is_file()


def test_backup_default_new_install_uses_xdg_without_legacy_data(
    isolated_home, monkeypatch
):
    assert paths.backup_dir() == str(
        isolated_home / ".local" / "share" / "clonegram-backups"
    )
    assert backup.load_settings()["dir"] == paths.backup_dir()
    legacy = isolated_home / "Projects" / "clonegram"
    legacy.mkdir(parents=True)
    (legacy / "forward-state.json").write_text("{}", encoding="utf-8")
    expected_legacy = str(isolated_home / "Projects" / "Backups" / "clonegram-backup")
    assert backup.load_settings()["dir"] == expected_legacy
    config_dir = isolated_home / ".config" / "clonegram"
    config_dir.mkdir(parents=True)
    (config_dir / "backup.json").write_text("{invalid", encoding="utf-8")
    assert backup.load_settings()["dir"] == expected_legacy


def test_migrate_backup_json_without_dir_moves_legacy_backups(
    isolated_home, monkeypatch
):
    legacy, legacy_config, _env_file, _unit = _make_legacy(isolated_home)
    legacy_backup = isolated_home / "Projects" / "Backups" / "clonegram-backup"
    legacy_backup.mkdir(parents=True)
    archived = legacy_backup / "clonegram-backup-20260101-000000.tar.gz"
    archived.write_bytes(b"x")
    (legacy_config / "backup.json").write_text("{}", encoding="utf-8")
    _set_xdg(monkeypatch, isolated_home)
    monkeypatch.setattr(xdg_migrate, "_worker_running", lambda: False)
    monkeypatch.setattr(xdg_migrate, "_daemon_reload", lambda: (True, ""))
    assert xdg_migrate.run(assume_yes=True) == 0
    new_backup = isolated_home / "xdg-data" / "clonegram-backups"
    assert (new_backup / archived.name).read_bytes() == b"x"
    assert not legacy_backup.exists()
    assert (isolated_home / "xdg-config" / "clonegram" / "backup.json").is_file()


def test_migrate_backup_json_explicit_legacy_dir_is_rewritten(
    isolated_home, monkeypatch
):
    legacy, legacy_config, _env_file, _unit = _make_legacy(isolated_home)
    legacy_backup = isolated_home / "Projects" / "Backups" / "clonegram-backup"
    legacy_backup.mkdir(parents=True)
    archived = legacy_backup / "clonegram-backup-20260101-000000.tar.gz"
    archived.write_bytes(b"x")
    (legacy_config / "backup.json").write_text(
        json.dumps({"dir": str(legacy_backup), "keep": 3}),
        encoding="utf-8",
    )
    _set_xdg(monkeypatch, isolated_home)
    monkeypatch.setattr(xdg_migrate, "_worker_running", lambda: False)
    monkeypatch.setattr(xdg_migrate, "_daemon_reload", lambda: (True, ""))
    assert xdg_migrate.run(assume_yes=True) == 0
    new_backup = isolated_home / "xdg-data" / "clonegram-backups"
    assert (new_backup / archived.name).read_bytes() == b"x"
    assert not legacy_backup.exists()
    settings = json.loads(
        (isolated_home / "xdg-config" / "clonegram" / "backup.json").read_text(
            encoding="utf-8"
        )
    )
    assert settings["dir"] == str(new_backup)
    assert settings["keep"] == 3


def test_migrate_backup_json_explicit_legacy_dir_without_dir(
    isolated_home, monkeypatch
):
    _legacy, legacy_config, _env_file, _unit = _make_legacy(isolated_home)
    legacy_backup = isolated_home / "Projects" / "Backups" / "clonegram-backup"
    (legacy_config / "backup.json").write_text(
        json.dumps({"dir": str(legacy_backup)}),
        encoding="utf-8",
    )
    _set_xdg(monkeypatch, isolated_home)
    monkeypatch.setattr(xdg_migrate, "_worker_running", lambda: False)
    monkeypatch.setattr(xdg_migrate, "_daemon_reload", lambda: (True, ""))
    assert xdg_migrate.run(assume_yes=True) == 0
    new_backup = isolated_home / "xdg-data" / "clonegram-backups"
    settings = json.loads(
        (isolated_home / "xdg-config" / "clonegram" / "backup.json").read_text(
            encoding="utf-8"
        )
    )
    assert settings["dir"] == str(new_backup)
    assert not legacy_backup.exists()


def test_migrate_unreadable_unit_aborts(isolated_home, monkeypatch, capsys):
    legacy, legacy_config, _env_file, _unit = _make_legacy(isolated_home)
    unit_dir = isolated_home / ".config" / "systemd" / "user"
    broken = unit_dir / "clonegram-broken.service"
    broken.write_text("[Service]\nExecStart=/bin/true\n", encoding="utf-8")
    _set_xdg(monkeypatch, isolated_home)
    monkeypatch.setattr(xdg_migrate, "_worker_running", lambda: False)
    original = xdg_migrate.Path.read_text

    def fail_read(path, *args, **kwargs):
        if str(path) == str(broken):
            raise OSError("permission denied")
        return original(path, *args, **kwargs)

    monkeypatch.setattr(xdg_migrate.Path, "read_text", fail_read)
    assert xdg_migrate.run(assume_yes=True) == 1
    assert "cannot read unit" in capsys.readouterr().err.lower()
    assert (legacy / "parts2-manifest.json").is_file()
    assert not (isolated_home / "xdg-data" / "clonegram").exists()
    assert "CLONEGRAM_DIR=" in (legacy_config / "env").read_text(encoding="utf-8")


def test_migrate_backup_json_custom_dir_is_preserved(isolated_home, monkeypatch):
    legacy, legacy_config, _env_file, _unit = _make_legacy(isolated_home)
    legacy_backup = isolated_home / "Projects" / "Backups" / "clonegram-backup"
    legacy_backup.mkdir(parents=True)
    custom = isolated_home / "custom-backups"
    (legacy_config / "backup.json").write_text(
        json.dumps({"dir": str(custom)}),
        encoding="utf-8",
    )
    _set_xdg(monkeypatch, isolated_home)
    monkeypatch.setattr(xdg_migrate, "_worker_running", lambda: False)
    monkeypatch.setattr(xdg_migrate, "_daemon_reload", lambda: (True, ""))
    assert xdg_migrate.run(assume_yes=True) == 0
    assert legacy_backup.is_dir()
    settings = json.loads(
        (isolated_home / "xdg-config" / "clonegram" / "backup.json").read_text(
            encoding="utf-8"
        )
    )
    assert settings["dir"] == str(custom)


def test_migrate_partial_xdg_markers_fall_back_safely(isolated_home, monkeypatch):
    legacy, legacy_config, _env_file, _unit = _make_legacy(isolated_home)
    xdg_data = isolated_home / ".local" / "share" / "clonegram"
    xdg_data.mkdir(parents=True)
    (xdg_data / "worker-state.json").write_text("{}", encoding="utf-8")
    # Legacy config already lives at the default XDG path; add a custom XDG
    # config dir with only a non-core marker.
    custom_config = isolated_home / "xdg-config"
    (custom_config / "clonegram").mkdir(parents=True)
    (custom_config / "clonegram" / "tui.json").write_text("{}", encoding="utf-8")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(custom_config))
    monkeypatch.setenv("XDG_DATA_HOME", str(isolated_home / ".local" / "share"))
    assert paths.resolve_data_dir() == str(legacy)
    assert paths.data_source() == "legacy"
    assert paths.data_conflict() is True
    assert paths.config_dir() == str(legacy_config)
    assert paths.config_conflict() is True
    assert config.env_file_path() == str(legacy_config / "env")
    assert paths.bot_token() == str(legacy_config / "bot.token")
    assert paths.tui_file() == str(custom_config / "clonegram" / "tui.json")


def test_broken_symlink_marker_is_not_counted(isolated_home, monkeypatch):
    legacy = isolated_home / "Projects" / "clonegram"
    legacy.mkdir(parents=True)
    (legacy / "forward-state.json").write_text("{}", encoding="utf-8")
    xdg_data = isolated_home / ".local" / "share" / "clonegram"
    xdg_data.mkdir(parents=True)
    (xdg_data / "parts2-manifest.json").symlink_to(isolated_home / "missing")
    assert paths.has_xdg_data() is False
    assert paths.resolve_data_dir() == str(legacy)


def test_migrate_xdg_rejects_symlink_env_and_root(isolated_home, monkeypatch, capsys):
    legacy, legacy_config, _env_file, _unit = _make_legacy(isolated_home)
    outside = isolated_home / "outside-env"
    outside.write_text("SECRET=1\n", encoding="utf-8")
    env_path = legacy_config / "env"
    env_path.unlink()
    env_path.symlink_to(outside)
    monkeypatch.setattr(xdg_migrate, "_worker_running", lambda: False)
    assert xdg_migrate.run(assume_yes=True) == 1
    assert "symbolic link" in capsys.readouterr().err.lower()
    assert env_path.is_symlink()
    assert outside.read_text(encoding="utf-8") == "SECRET=1\n"

    external = isolated_home / "external-data"
    external.mkdir()
    (external / "forward-state.json").write_text("{}", encoding="utf-8")
    shutil_legacy = isolated_home / "Projects" / "clonegram"
    os.rename(shutil_legacy, isolated_home / "Projects" / "old-data")
    shutil_legacy.symlink_to(external, target_is_directory=True)
    _set_xdg(monkeypatch, isolated_home)
    assert xdg_migrate.run(assume_yes=True) == 1
    assert "symbolic link" in capsys.readouterr().err.lower()
    assert (external / "forward-state.json").is_file()


def test_migrate_xdg_rejects_incomplete_artifacts(isolated_home, monkeypatch, capsys):
    legacy, _legacy_config, _env_file, _unit = _make_legacy(isolated_home)
    (legacy / ".worker.migrate-1.old").mkdir()
    _set_xdg(monkeypatch, isolated_home)
    monkeypatch.setattr(xdg_migrate, "_worker_running", lambda: False)
    assert xdg_migrate.run(assume_yes=True) == 1
    assert "incomplete previous migration" in capsys.readouterr().err.lower()
    assert (legacy / "parts2-manifest.json").is_file()
    assert not (isolated_home / "xdg-data" / "clonegram").exists()


def test_migrate_scandir_error_aborts_before_writes(isolated_home, monkeypatch, capsys):
    legacy, _legacy_config, env_file, _unit = _make_legacy(isolated_home)
    _set_xdg(monkeypatch, isolated_home)
    monkeypatch.setattr(xdg_migrate, "_worker_running", lambda: False)
    real_scandir = os.scandir

    def fail_scandir(path):
        if os.path.abspath(str(path)) == str(legacy):
            raise OSError("permission denied")
        return real_scandir(path)

    monkeypatch.setattr(xdg_migrate.os, "scandir", fail_scandir)
    assert xdg_migrate.run(assume_yes=True) == 1
    assert "cannot read directory" in capsys.readouterr().err.lower()
    assert "CLONEGRAM_DIR=" in env_file.read_text(encoding="utf-8")
    assert not (isolated_home / "xdg-data" / "clonegram").exists()


def test_home_dir_falls_back_when_env_invalid(isolated_home, monkeypatch):
    monkeypatch.setenv("HOME", "relative/home")
    assert os.path.isabs(paths.home_dir())
    monkeypatch.setenv("HOME", "")
    assert os.path.isabs(paths.home_dir())


def test_worker_running_checks_legacy_pid_systemd_and_errors(
    isolated_home, monkeypatch
):
    monkeypatch.setattr(service, "systemd_active", lambda: False)
    monkeypatch.setattr(service, "tmux_active", lambda: False)
    monkeypatch.setattr(service, "is_worker_pid", lambda pid: pid == 12345)
    legacy = isolated_home / "Projects" / "clonegram"
    legacy.mkdir(parents=True)
    (legacy / "worker.pid").write_text("12345\n", encoding="utf-8")
    assert xdg_migrate._worker_running() is True
    (legacy / "worker.pid").unlink()
    monkeypatch.setattr(service, "systemd_active", lambda: True)
    assert xdg_migrate._worker_running() is True
    monkeypatch.setattr(service, "systemd_active", lambda: False)
    assert xdg_migrate._worker_running() is False
    monkeypatch.setattr(
        service, "systemd_active", lambda: (_ for _ in ()).throw(RuntimeError("x"))
    )
    assert xdg_migrate._worker_running() is True

    lock_path = legacy / "worker.lock"
    handle = open(lock_path, "w", encoding="utf-8")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert xdg_migrate._lock_held(str(lock_path)) is True
    finally:
        fcntl.flock(handle, fcntl.LOCK_UN)
        handle.close()
    assert xdg_migrate._lock_held(str(lock_path)) is False


def test_atomic_prepare_temp_creates_private_parent(tmp_path):
    old = os.umask(0)
    try:
        path = tmp_path / "new-config" / "secret.json"
        atomic.atomic_write_text(str(path), "{}", mode=0o600)
    finally:
        os.umask(old)
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_tui_and_backup_settings_create_private_dirs(tmp_path):
    old = os.umask(0)
    try:
        tui_path = tmp_path / "tui-config" / "tui.json"
        tui_config.save_settings({"theme": "light"}, path=str(tui_path))
        backup_path = tmp_path / "backup-config" / "backup.json"
        backup.save_settings({"dir": str(tmp_path / "b")}, path=str(backup_path))
    finally:
        os.umask(old)
    assert stat.S_IMODE(tui_path.parent.stat().st_mode) == 0o700
    assert stat.S_IMODE(backup_path.parent.stat().st_mode) == 0o700


def test_default_config_dir_permissions_are_tightened(isolated_home, monkeypatch):
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    config_dir = isolated_home / ".config" / "clonegram"
    config_dir.mkdir(parents=True)
    os.chmod(config_dir, 0o755)
    tui_config.save_settings({"theme": "light"})
    assert stat.S_IMODE(config_dir.stat().st_mode) == 0o700
    os.chmod(config_dir, 0o755)
    backup.save_settings({"dir": str(isolated_home / "b")})
    assert stat.S_IMODE(config_dir.stat().st_mode) == 0o700


def test_rollback_conflict_preserves_tombstone_holder(tmp_path):
    source = tmp_path / "source"
    holder = tmp_path / "holder"
    holder.mkdir()
    tombstone = holder / "payload"
    tombstone.write_text("original", encoding="utf-8")
    source.write_text("newer", encoding="utf-8")
    dest = tmp_path / "dest"
    record = {
        "source": str(source),
        "dest": str(dest),
        "copied": False,
        "tombstone": str(tombstone),
        "tombstone_dir": str(holder),
        "snapshot": None,
    }
    errors = xdg_migrate._rollback_moves([record])
    assert errors and "rollback conflict" in errors[0]
    assert tombstone.read_text(encoding="utf-8") == "original"
    assert holder.is_dir()
