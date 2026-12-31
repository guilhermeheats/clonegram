import fcntl
import hashlib
import io
import json
import os
import tarfile
import time
from pathlib import Path

import pytest

from clonegram import __version__, backup, paths


def _source(tmp_path):
    src = tmp_path / "clone"
    src.mkdir()
    (src / "forward-state.json").write_text(
        json.dumps({"100:001.json": {"status": "done"}}), encoding="utf-8"
    )
    (src / "parts2-manifest.json").write_text(
        json.dumps([{"sid": 100, "name": "001.json"}]), encoding="utf-8"
    )
    (src / "dest-topics.json").write_text(
        json.dumps({"100": {"thread_id": 7}}), encoding="utf-8"
    )
    (src / "full-raw.json").write_text(json.dumps({"messages": []}), encoding="utf-8")
    part = src / "parts2" / "100" / "001.json"
    part.parent.mkdir(parents=True)
    part.write_text(json.dumps({"id": 999, "messages": []}), encoding="utf-8")
    (src / "bot.token").write_text("SECRET", encoding="utf-8")
    (src / "env").write_text("SECRET=1\n", encoding="utf-8")
    (src / ".env").write_text("SECRET=2\n", encoding="utf-8")
    (src / "forward-logs").mkdir()
    (src / "forward-logs" / "x.log").write_text("log", encoding="utf-8")
    (src / "tmp").mkdir()
    (src / "tmp" / "x").write_text("tmp", encoding="utf-8")
    return src


def _settings(tmp_path, **overrides):
    data = {
        "enabled": False,
        "dir": str(tmp_path / "out"),
        "keep": 2,
        "include_raw": True,
    }
    data.update(overrides)
    return data


def _env(tmp_path, monkeypatch):
    path = tmp_path / "backup.json"
    monkeypatch.setenv("CLONEGRAM_BACKUP_FILE", str(path))
    return path


def test_defaults_and_save(tmp_path, monkeypatch):
    path = _env(tmp_path, monkeypatch)
    expected = {**backup.DEFAULTS, "dir": paths.backup_dir()}
    assert backup.load_settings() == expected
    data = backup.save_settings(
        {
            "dir": str(tmp_path / "dest"),
            "enabled": True,
            "keep": 0,
            "include_raw": False,
        }
    )
    assert data["dir"] == str(tmp_path / "dest")
    assert data["enabled"] is True
    assert data["keep"] == backup.DEFAULTS["keep"]
    assert data["include_raw"] is False
    assert backup.load_settings()["enabled"] is True
    assert oct(path.stat().st_mode & 0o777) == "0o600"
    path.write_text("{invalid", encoding="utf-8")
    assert backup.load_settings() == expected


def test_run_creates_archive_and_excludes_secrets(tmp_path, capsys):
    src = _source(tmp_path)
    settings = _settings(tmp_path)
    assert backup.run(settings, source=src, now=1_700_000_000) == 0
    dest = Path(settings["dir"])
    archives = list(dest.glob("clonegram-backup-*.tar.gz"))
    assert len(archives) == 1
    archive = archives[0]
    sha_file = Path(str(archive) + ".sha256")
    assert sha_file.exists()
    assert oct(dest.stat().st_mode & 0o777) == "0o700"
    assert oct(archive.stat().st_mode & 0o777) == "0o600"
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    assert sha_file.read_text(encoding="utf-8").split()[0] == digest
    with tarfile.open(archive, "r:gz") as tar:
        names = tar.getnames()
        meta = json.loads(tar.extractfile("backup-meta.json").read())
    assert "forward-state.json" in names
    assert "parts2-manifest.json" in names
    assert "parts2/100/001.json" in names
    assert "full-raw.json" in names
    assert "backup-meta.json" in names
    assert "bot.token" not in names
    assert "env" not in names
    assert ".env" not in names
    assert not any(n.startswith("forward-logs") for n in names)
    assert not any(n.startswith("tmp/") for n in names)
    assert meta["excluded"]
    assert meta["version"] == __version__
    assert "backup:" in capsys.readouterr().out


def test_dry_run_and_scheduled_disabled(tmp_path, capsys):
    src = _source(tmp_path)
    settings = _settings(tmp_path)
    assert backup.run(settings, dry_run=True, source=src) == 0
    assert not Path(settings["dir"]).exists()
    assert "full-raw.json" in capsys.readouterr().out
    assert backup.run(settings, scheduled=True, source=src) == 0
    assert not Path(settings["dir"]).exists()
    assert "automatic backup disabled" in capsys.readouterr().out
    assert backup.run(settings, source=src, now=1_700_000_000) == 0
    assert list(Path(settings["dir"]).glob("clonegram-backup-*.tar.gz"))


def test_retention_removes_only_old_backups(tmp_path):
    src = _source(tmp_path)
    settings = _settings(tmp_path)
    dest = Path(settings["dir"])
    dest.mkdir()
    for stamp in ("20260101-000000", "20260102-000000"):
        archive = dest / f"clonegram-backup-{stamp}.tar.gz"
        archive.write_bytes(b"old")
        Path(str(archive) + ".sha256").write_text("old  x\n", encoding="utf-8")
    notes = dest / "notes.txt"
    notes.write_text("keep", encoding="utf-8")
    assert backup.run(settings, source=src, now=time.time()) == 0
    names = sorted(p.name for p in dest.glob("clonegram-backup-*.tar.gz"))
    assert len(names) == 2
    assert "clonegram-backup-20260101-000000.tar.gz" not in names
    assert not (dest / "clonegram-backup-20260101-000000.tar.gz.sha256").exists()
    assert notes.exists()


def test_missing_required_fails(tmp_path):
    src = _source(tmp_path)
    (src / "forward-state.json").unlink()
    with pytest.raises(SystemExit):
        backup.run(_settings(tmp_path), source=src)


def test_setup_flags(tmp_path, monkeypatch):
    _env(tmp_path, monkeypatch)
    applied = []
    monkeypatch.setattr(
        backup, "apply_timer", lambda settings=None: applied.append(settings) or 0
    )
    assert (
        backup.setup(
            dir=str(tmp_path / "dest"),
            enabled=True,
            keep=3,
            include_raw=False,
        )
        == 0
    )
    settings = backup.load_settings()
    assert settings["dir"] == str(tmp_path / "dest")
    assert settings["enabled"] is True
    assert settings["keep"] == 3
    assert settings["include_raw"] is False
    assert applied == [settings]


def test_install_uninstall_timer(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(backup, "UNIT_DIR", str(tmp_path))
    monkeypatch.setattr(
        backup,
        "_systemctl",
        lambda *args: calls.append(args) or (True, ""),
    )
    assert backup.install_timer() == 0
    service = (tmp_path / "clonegram-backup.service").read_text(encoding="utf-8")
    timer = (tmp_path / "clonegram-backup.timer").read_text(encoding="utf-8")
    assert "backup run --scheduled" in service
    assert "OnCalendar=" in timer
    assert "Persistent=true" in timer
    assert ("daemon-reload",) in calls
    assert ("enable", "--now", "clonegram-backup.timer") in calls
    assert backup.uninstall_timer() == 0
    assert not (tmp_path / "clonegram-backup.service").exists()
    assert not (tmp_path / "clonegram-backup.timer").exists()
    assert ("disable", "--now", "clonegram-backup.timer") in calls


def test_uninstall_timer_absent_is_idempotent(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(backup, "UNIT_DIR", str(tmp_path))
    monkeypatch.setattr(
        backup, "_systemctl", lambda *args: calls.append(args) or (False, "boom")
    )
    assert backup.uninstall_timer() == 0
    assert calls == []


def test_set_enabled_disable_failure_keeps_disabled(tmp_path, monkeypatch):
    _env(tmp_path, monkeypatch)
    backup.save_settings({"enabled": True})
    monkeypatch.setattr(backup, "apply_timer", lambda settings=None: 1)
    assert backup.set_enabled(False) == 1
    assert backup.load_settings()["enabled"] is False


def test_apply_timer_switches(monkeypatch):
    calls = []
    monkeypatch.setattr(
        backup, "install_timer", lambda quiet=False: calls.append("install") or 0
    )
    monkeypatch.setattr(
        backup, "uninstall_timer", lambda quiet=False: calls.append("uninstall") or 0
    )
    backup.apply_timer({"enabled": True})
    backup.apply_timer({"enabled": False})
    assert calls == ["install", "uninstall"]


def test_list_backups(tmp_path):
    dest = tmp_path / "out"
    dest.mkdir()
    (dest / "clonegram-backup-20260101-000000.tar.gz").write_bytes(b"x")
    (dest / "other.tar.gz").write_bytes(b"y")
    settings = {"dir": str(dest)}
    items = backup.list_backups(settings)
    assert len(items) == 1
    assert items[0]["name"] == "clonegram-backup-20260101-000000.tar.gz"
    assert items[0]["sha"] is False


def test_dest_inside_source_rejected(tmp_path):
    src = _source(tmp_path)
    settings = _settings(tmp_path, dir=str(src / "parts2" / "backups"))
    with pytest.raises(SystemExit):
        backup.run(settings, source=src)


def test_existing_dest_permissions_preserved(tmp_path):
    src = _source(tmp_path)
    dest = tmp_path / "out"
    dest.mkdir()
    os.chmod(dest, 0o755)
    settings = _settings(tmp_path)
    assert backup.run(settings, source=src, now=time.time()) == 0
    assert oct(dest.stat().st_mode & 0o777) == "0o755"


def test_include_raw_false(tmp_path):
    src = _source(tmp_path)
    settings = _settings(tmp_path, include_raw=False)
    assert backup.run(settings, source=src, now=1_700_000_000) == 0
    archive = next(Path(settings["dir"]).glob("clonegram-backup-*.tar.gz"))
    with tarfile.open(archive, "r:gz") as tar:
        names = tar.getnames()
    assert "full-raw.json" not in names
    assert "forward-state.json" in names


def test_run_lock_conflict(tmp_path):
    src = _source(tmp_path)
    settings = _settings(tmp_path)
    dest = Path(settings["dir"])
    dest.mkdir()
    with open(dest / backup.LOCK_NAME, "a", encoding="utf-8") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(SystemExit):
            backup.run(settings, source=src)


def test_verify_ok_and_corrupt(tmp_path, capsys):
    src = _source(tmp_path)
    settings = _settings(tmp_path)
    assert backup.run(settings, source=src, now=1_700_000_000) == 0
    assert backup.verify(settings=settings) == 0
    archive = next(Path(settings["dir"]).glob("clonegram-backup-*.tar.gz"))
    archive.write_bytes(b"corrupt")
    assert backup.verify(settings=settings) == 1
    assert "error:" in capsys.readouterr().err


def test_forbidden_inside_parts_cleans_up(tmp_path):
    src = _source(tmp_path)
    (src / "parts2" / "100" / "bot.token").write_text("SECRET", encoding="utf-8")
    settings = _settings(tmp_path)
    with pytest.raises(SystemExit):
        backup.run(settings, source=src, now=1_700_000_000)
    dest = Path(settings["dir"])
    assert not list(dest.glob("clonegram-backup-*"))
    assert not list(dest.glob("*.tmp"))


def test_install_timer_error(tmp_path, monkeypatch, capsys):
    blocker = tmp_path / "blocker"
    blocker.write_text("x", encoding="utf-8")
    monkeypatch.setattr(backup, "UNIT_DIR", str(blocker))
    assert backup.install_timer() == 1
    assert "error:" in capsys.readouterr().err


def test_setup_rolls_back_enabled_on_timer_failure(tmp_path, monkeypatch):
    _env(tmp_path, monkeypatch)
    monkeypatch.setattr(backup, "apply_timer", lambda settings=None: 1)
    assert (
        backup.setup(
            dir=str(tmp_path / "dest"),
            enabled=True,
            keep=3,
            include_raw=True,
        )
        == 1
    )
    assert backup.load_settings()["enabled"] is False


def test_set_enabled_rolls_back_on_timer_failure(tmp_path, monkeypatch):
    _env(tmp_path, monkeypatch)
    monkeypatch.setattr(backup, "apply_timer", lambda settings=None: 1)
    assert backup.set_enabled(True) == 1
    assert backup.load_settings()["enabled"] is False


def test_setup_rolls_back_previous_enabled(tmp_path, monkeypatch):
    _env(tmp_path, monkeypatch)
    backup.save_settings({"enabled": True})
    monkeypatch.setattr(backup, "apply_timer", lambda settings=None: 1)
    assert (
        backup.setup(
            dir=str(tmp_path / "dest"),
            enabled=True,
            keep=3,
            include_raw=True,
        )
        == 1
    )
    assert backup.load_settings()["enabled"] is True


def test_setup_rolls_back_full_settings_on_timer_failure(tmp_path, monkeypatch):
    _env(tmp_path, monkeypatch)
    previous = backup.save_settings(
        {
            "dir": str(tmp_path / "old"),
            "enabled": False,
            "keep": 7,
            "include_raw": False,
        }
    )
    monkeypatch.setattr(backup, "apply_timer", lambda settings=None: 1)
    assert (
        backup.setup(
            dir=str(tmp_path / "new"),
            enabled=True,
            keep=3,
            include_raw=True,
        )
        == 1
    )
    assert backup.load_settings() == previous


def _write_archive(dest, state, manifest, members=None):
    dest.mkdir(parents=True, exist_ok=True)
    archive = dest / "clonegram-backup-20260101-000000.tar.gz"
    entries = {
        "forward-state.json": json.dumps(state).encode("utf-8"),
        "parts2-manifest.json": json.dumps(manifest).encode("utf-8"),
    }
    entries.update(members or {})
    with tarfile.open(archive, "w:gz") as tar:
        directory = tarfile.TarInfo("parts2/")
        directory.type = tarfile.DIRTYPE
        tar.addfile(directory)
        for name, data in entries.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    Path(str(archive) + ".sha256").write_text(
        f"{digest}  {archive.name}\n", encoding="utf-8"
    )
    return archive


def test_verify_reports_missing_manifest_part(tmp_path, capsys):
    dest = tmp_path / "out"
    _write_archive(dest, {}, [{"sid": 1, "name": "001.json"}])
    assert backup.verify(settings=_settings(tmp_path, dir=str(dest))) == 1
    err = capsys.readouterr().err
    assert "parts2/1/001.json" in err
    assert "missing part file(s)" in err


def test_verify_rejects_state_done_without_manifest_or_divergent(tmp_path, capsys):
    dest = tmp_path / "out1"
    _write_archive(
        dest,
        {"2:001.json": {"status": "done"}},
        [],
        members={"parts2/2/001.json": b"{}"},
    )
    assert backup.verify(settings=_settings(tmp_path, dir=str(dest))) == 1
    assert "done state without block in manifest" in capsys.readouterr().err

    dest2 = tmp_path / "out2"
    _write_archive(
        dest2,
        {"1:001.json": {"status": "done", "count": 5, "bytes": 10}},
        [{"sid": 1, "name": "001.json", "count": 1, "bytes": 10}],
        members={"parts2/1/001.json": b"{}"},
    )
    assert backup.verify(settings=_settings(tmp_path, dir=str(dest2))) == 1
    assert "done state divergent from manifest" in capsys.readouterr().err


def test_run_rejects_missing_manifest_part_before_archiving(tmp_path):
    src = _source(tmp_path)
    (src / "parts2" / "100" / "001.json").unlink()
    settings = _settings(tmp_path)
    with pytest.raises(SystemExit) as exc:
        backup.run(settings, source=src, now=1_700_000_000)
    assert "missing part file(s)" in str(exc.value)
    dest = Path(settings["dir"])
    assert not dest.exists()


def test_temp_archive_is_private_with_existing_dest(tmp_path, monkeypatch):
    src = _source(tmp_path)
    dest = tmp_path / "out"
    dest.mkdir()
    os.chmod(dest, 0o755)
    settings = _settings(tmp_path)
    real_open = backup.tarfile.open
    modes = []

    def fake_open(name, mode="r", *args, **kwargs):
        if mode == "w:gz":
            modes.append(oct(Path(name).stat().st_mode & 0o777))
        return real_open(name, mode, *args, **kwargs)

    monkeypatch.setattr(backup.tarfile, "open", fake_open)
    assert backup.run(settings, source=src, now=time.time()) == 0
    assert modes == ["0o600"]


def test_verify_truncated_gzip(tmp_path, capsys):
    src = _source(tmp_path)
    settings = _settings(tmp_path)
    assert backup.run(settings, source=src, now=1_700_000_000) == 0
    archive = next(Path(settings["dir"]).glob("clonegram-backup-*.tar.gz"))
    data = archive.read_bytes()
    archive.write_bytes(data[: len(data) // 2])
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    Path(str(archive) + ".sha256").write_text(
        f"{digest}  {archive.name}\n", encoding="utf-8"
    )
    assert backup.verify(settings=settings) == 1
    assert "error:" in capsys.readouterr().err


def test_lock_non_contention_error(tmp_path, monkeypatch):
    src = _source(tmp_path)
    settings = _settings(tmp_path)
    dest = Path(settings["dir"])
    dest.mkdir()

    def fail(_fd, _op):
        raise OSError(13, "denied")

    monkeypatch.setattr(backup.fcntl, "flock", fail)
    with pytest.raises(SystemExit) as exc:
        backup.run(settings, source=src)
    assert "backup lock" in str(exc.value)


def test_backup_unit_text_separates_repo_and_base(monkeypatch):
    monkeypatch.setattr(backup, "REPO", "/repo")
    monkeypatch.setattr(backup.paths, "BASE", "/data")
    text = backup._unit_text(backup.SERVICE_TEMPLATE)
    assert "WorkingDirectory=/repo" in text
    assert "Environment=CLONEGRAM_DIR=/data" in text


def test_setup_interactive_prompts_reject_legacy_answers(tmp_path, monkeypatch):
    _env(tmp_path, monkeypatch)
    monkeypatch.setattr(backup, "apply_timer", lambda settings=None: 0)

    class FakeStdin:
        def isatty(self):
            return True

    prompts = []
    answers = iter([str(tmp_path / "dest"), "sim", "3", "não"])

    def answer(prompt):
        prompts.append(prompt)
        return next(answers)

    monkeypatch.setattr(backup.sys, "stdin", FakeStdin())
    monkeypatch.setattr("builtins.input", answer)
    current = backup.load_settings()
    assert backup.setup() == 0
    settings = backup.load_settings()
    assert settings["dir"] == str(tmp_path / "dest")
    assert settings["enabled"] is current["enabled"]
    assert settings["keep"] == 3
    assert settings["include_raw"] is current["include_raw"]
    assert any("Enable automatic backup?" in prompt for prompt in prompts)
    assert any("Include full-raw.json?" in prompt for prompt in prompts)
