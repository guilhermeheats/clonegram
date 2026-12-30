import stat
import subprocess
import sys
from types import SimpleNamespace

import pytest

from clonegram import cli, install, service, systemd_units


def test_install_rejects_invalid_unit_name(monkeypatch, capsys):
    for name in ("../x.service", "a/b.service", "-now.service", "x.txt", ""):
        assert install.run(dry_run=True, unit_name=name) == 2
        assert "invalid unit-name" in capsys.readouterr().err


def test_deps_requires_only_tdl_and_python(monkeypatch):
    monkeypatch.setattr(
        install.shutil,
        "which",
        lambda binary: "/bin/" + binary if binary in ("tdl", "python3") else None,
    )
    install._deps()


def test_deps_fail_without_tdl(monkeypatch):
    monkeypatch.setattr(
        install.shutil,
        "which",
        lambda binary: "/bin/" + binary if binary == "python3" else None,
    )
    with pytest.raises(SystemExit):
        install._deps()


def test_deps_package_mode_only_requires_tdl(tmp_path, monkeypatch):
    repo = tmp_path / "site-packages"
    repo.mkdir()
    monkeypatch.setattr(install, "REPO", str(repo))
    monkeypatch.setattr(
        install.shutil,
        "which",
        lambda binary: "/bin/" + binary if binary == "tdl" else None,
    )
    install._deps()


def test_write_env_preserves_tuning_keys(tmp_path, monkeypatch):
    env = tmp_path / "env"
    env.write_text("CLONEGRAM_TDL_THREADS=8\n", encoding="utf-8")
    monkeypatch.setenv("CLONEGRAM_ENV_FILE", str(env))
    install._write_env("1", "2", "-1003")
    text = env.read_text(encoding="utf-8")
    assert "CLONEGRAM_TDL_THREADS=8" in text
    assert "CLONEGRAM_SOURCE_ID=1" in text
    assert "CLONEGRAM_CHAT_ID=-1003" in text


def test_unit_text_uses_repo_base_and_tmp_mode(tmp_path, monkeypatch):
    template = tmp_path / "clonegram.service"
    template.write_text(
        "\n".join(
            [
                "[Service]",
                "WorkingDirectory=%h/Projects/clonegram",
                "Environment=CLONEGRAM_DIR=%h/Projects/clonegram",
                "StandardOutput=append:%h/Projects/clonegram/forward-run.log",
                "StandardError=append:%h/Projects/clonegram/forward-run.log",
                "ExecStart=/usr/bin/python3 -u -m clonegram worker",
            ]
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(install, "UNIT_TEMPLATE", str(template))
    monkeypatch.setattr(install, "REPO", "/repo")
    monkeypatch.setattr(install.paths, "BASE", "/data")

    text = install._unit_text("custom.service", "disk")
    assert "WorkingDirectory=/repo" in text
    assert "Environment=CLONEGRAM_DIR=/data" in text
    assert "Environment=CLONEGRAM_TMP_MODE=disk" in text
    assert "StandardOutput=append:/data/forward-run.log" in text
    assert "StandardError=append:/data/forward-run.log" in text
    assert f"{sys.executable} -u -m clonegram worker" in text


def test_set_unit_updates_service_and_cli(monkeypatch):
    monkeypatch.setattr(service, "UNIT", "old.service")
    monkeypatch.setattr(cli, "UNIT", "old.service")
    install._set_unit("custom.service")
    assert service.UNIT == "custom.service"
    assert cli.UNIT == "custom.service"


def test_service_template_has_resource_and_stop_controls():
    text = systemd_units.read_template(install.UNIT_TEMPLATE)
    for line in (
        "CPUWeight=20",
        "IOWeight=10",
        "Nice=10",
        "TimeoutStopSec=120",
        "Restart=on-failure",
    ):
        assert line in text


def test_write_token_is_private(tmp_path):
    path = tmp_path / "bot.token"
    install._write_token(str(path), "secret")
    assert path.read_text(encoding="utf-8") == "secret"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_install_wrapper_creates_executable_and_updates_idempotently(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(install, "HOME", str(tmp_path))
    monkeypatch.setattr(install, "REPO", "/opt/clone gram/repo")
    wrapper = install._install_wrapper()
    assert wrapper == tmp_path / ".local" / "bin" / "clonegram"
    assert stat.S_IMODE(wrapper.stat().st_mode) == 0o755
    expected = "#!/bin/sh\nset -eu\nexec '/opt/clone gram/repo/clonegram.sh' \"$@\"\n"
    assert wrapper.read_text(encoding="utf-8") == expected

    wrapper.write_text("old", encoding="utf-8")
    wrapper.chmod(0o644)
    assert install._install_wrapper() == wrapper
    assert wrapper.read_text(encoding="utf-8") == expected
    assert stat.S_IMODE(wrapper.stat().st_mode) == 0o755


def test_install_wrapper_executes_repo_script_outside_repo(tmp_path, monkeypatch):
    repo = tmp_path / "repo with space"
    repo.mkdir()
    script = repo / "clonegram.sh"
    script.write_text('#!/bin/sh\necho "wrapper-ok:$*"\n', encoding="utf-8")
    script.chmod(0o755)
    monkeypatch.setattr(install, "HOME", str(tmp_path / "home"))
    monkeypatch.setattr(install, "REPO", str(repo))
    wrapper = install._install_wrapper()

    result = subprocess.run(
        [str(wrapper), "help", "backup"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0
    assert result.stdout.strip() == "wrapper-ok:help backup"


def test_local_bin_in_path(tmp_path, monkeypatch):
    monkeypatch.setattr(install, "HOME", str(tmp_path))
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    assert not install._local_bin_in_path()
    monkeypatch.setenv("PATH", f"/usr/bin:{tmp_path}/.local/bin")
    assert install._local_bin_in_path()


def test_install_dry_run_reports_wrapper_without_writing(tmp_path, monkeypatch, capsys):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "clonegram.sh").write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.setattr(install, "HOME", str(tmp_path))
    monkeypatch.setattr(install, "REPO", str(repo))
    monkeypatch.setattr(
        install.paths, "user_unit_dir", lambda: str(tmp_path / "systemd-user")
    )
    monkeypatch.setattr(install.config, "load_env_file", lambda: None)
    monkeypatch.setattr(install, "_deps", lambda: None)
    monkeypatch.setattr(install.config, "env_file_path", lambda: tmp_path / "env")
    monkeypatch.setattr(install.paths, "BOT_TOKEN", str(tmp_path / "bot.token"))
    monkeypatch.setenv("PATH", "/usr/bin:/bin")

    assert install.run(dry_run=True) == 0
    captured = capsys.readouterr()
    assert "[dry] would create ~/.local/bin/clonegram" in captured.out
    assert "~/.local/bin is not in PATH" in captured.err
    assert not (tmp_path / ".local").exists()


def test_install_run_creates_wrapper(tmp_path, monkeypatch, capsys):
    home = tmp_path / "home"
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "clonegram.sh").write_text("#!/bin/sh\n", encoding="utf-8")
    env_path = tmp_path / "env"
    env_path.write_text("CLONEGRAM_SOURCE_ID=1\n", encoding="utf-8")
    token_path = tmp_path / "bot.token"
    token_path.write_text("token", encoding="utf-8")
    monkeypatch.setattr(install, "HOME", str(home))
    monkeypatch.setattr(install, "REPO", str(repo))
    monkeypatch.setattr(install.paths, "BASE", str(tmp_path / "data"))
    monkeypatch.setattr(
        install.paths, "user_unit_dir", lambda: str(tmp_path / "systemd-user")
    )
    monkeypatch.setattr(install.config, "load_env_file", lambda: None)
    monkeypatch.setattr(install, "_deps", lambda: None)
    monkeypatch.setattr(install.config, "env_file_path", lambda: env_path)
    monkeypatch.setattr(install.paths, "BOT_TOKEN", str(token_path))
    monkeypatch.setattr(install.config, "chat_id", lambda: "-1003")
    monkeypatch.setattr(
        install,
        "_validate_bot",
        lambda chat: {"result": {"username": "bot"}},
    )
    monkeypatch.setattr(
        install,
        "_systemctl",
        lambda *args: SimpleNamespace(returncode=0, stdout="", stderr=""),
    )
    monkeypatch.setattr(install, "_unit_text", lambda *args: "unit")
    monkeypatch.setattr(install.alert, "install", lambda: 0)
    monkeypatch.setattr(service, "UNIT", service.UNIT)
    monkeypatch.setattr(cli, "UNIT", cli.UNIT)
    monkeypatch.delenv("USER", raising=False)
    monkeypatch.setenv("PATH", f"/usr/bin:{home}/.local/bin")

    assert install.run(alerts=False) == 0
    wrapper = home / ".local" / "bin" / "clonegram"
    assert wrapper.exists()
    assert stat.S_IMODE(wrapper.stat().st_mode) == 0o755
    assert str(wrapper) in capsys.readouterr().out
    assert (tmp_path / "data").is_dir()


def test_install_package_mode_preserves_pipx_launcher(tmp_path, monkeypatch, capsys):
    home = tmp_path / "home"
    repo = tmp_path / "site-packages"
    repo.mkdir()
    launcher = home / ".local" / "bin" / "clonegram"
    launcher.parent.mkdir(parents=True)
    launcher.write_text("#!/bin/sh\n# pipx launcher\n", encoding="utf-8")
    launcher.chmod(0o755)
    env_path = tmp_path / "env"
    env_path.write_text("CLONEGRAM_SOURCE_ID=1\n", encoding="utf-8")
    token_path = tmp_path / "bot.token"
    token_path.write_text("token", encoding="utf-8")
    monkeypatch.setattr(install, "HOME", str(home))
    monkeypatch.setattr(install, "REPO", str(repo))
    monkeypatch.setattr(install.paths, "BASE", str(tmp_path / "data"))
    monkeypatch.setattr(
        install.paths, "user_unit_dir", lambda: str(tmp_path / "systemd-user")
    )
    monkeypatch.setattr(install.config, "load_env_file", lambda: None)
    monkeypatch.setattr(install, "_deps", lambda: None)
    monkeypatch.setattr(install.config, "env_file_path", lambda: env_path)
    monkeypatch.setattr(install.paths, "BOT_TOKEN", str(token_path))
    monkeypatch.setattr(install.config, "chat_id", lambda: "-1003")
    monkeypatch.setattr(
        install,
        "_validate_bot",
        lambda chat: {"result": {"username": "bot"}},
    )
    monkeypatch.setattr(
        install,
        "_systemctl",
        lambda *args: SimpleNamespace(returncode=0, stdout="", stderr=""),
    )
    monkeypatch.setattr(install, "_unit_text", lambda *args: "unit")
    monkeypatch.setattr(install.alert, "install", lambda: 0)
    monkeypatch.setattr(service, "UNIT", service.UNIT)
    monkeypatch.setattr(cli, "UNIT", cli.UNIT)
    monkeypatch.delenv("USER", raising=False)
    monkeypatch.setenv("PATH", f"/usr/bin:{home}/.local/bin")

    assert install.run(alerts=False) == 0
    assert launcher.read_text(encoding="utf-8") == "#!/bin/sh\n# pipx launcher\n"
    assert "using package console script" in capsys.readouterr().out


def test_install_package_mode_dry_run_does_not_touch_launcher(
    tmp_path, monkeypatch, capsys
):
    home = tmp_path / "home"
    repo = tmp_path / "site-packages"
    repo.mkdir()
    launcher = home / ".local" / "bin" / "clonegram"
    launcher.parent.mkdir(parents=True)
    launcher.write_text("sentinel", encoding="utf-8")
    monkeypatch.setattr(install, "HOME", str(home))
    monkeypatch.setattr(install, "REPO", str(repo))
    monkeypatch.setattr(
        install.paths, "user_unit_dir", lambda: str(tmp_path / "systemd-user")
    )
    monkeypatch.setattr(install.config, "load_env_file", lambda: None)
    monkeypatch.setattr(install, "_deps", lambda: None)
    monkeypatch.setattr(install.config, "env_file_path", lambda: tmp_path / "env")
    monkeypatch.setattr(install.paths, "BOT_TOKEN", str(tmp_path / "bot.token"))
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    assert install.run(dry_run=True) == 0
    out = capsys.readouterr().out
    assert "local wrapper not created; using package console script" in out
    assert launcher.read_text(encoding="utf-8") == "sentinel"
