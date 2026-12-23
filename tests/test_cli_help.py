from pathlib import Path

import pytest

from clonegram import cli

ROOT = Path(__file__).resolve().parents[1]
MAN_PAGE = ROOT / "docs" / "clonegram.1"

COMMANDS = [
    "status",
    "doctor",
    "worker",
    "pause",
    "resume",
    "login",
    "start",
    "service",
    "stop",
    "restart",
    "logs",
    "prune-logs",
    "alert",
    "backup",
    "install",
    "bootstrap",
    "deploy",
    "tune",
    "bench",
    "tui",
    "verify-topic",
    "repair-topic",
    "deep-verify",
    "reset-topic",
    "retry",
]

SUMMARIES = {
    "status": "Show worker status and progress",
    "doctor": "Check dependencies, bot, disk, systemd and locks",
    "worker": "Run the clone worker",
    "pause": "Request worker pause after the current block",
    "resume": "Resume a paused worker",
    "login": "Log in to tdl",
    "start": "Start the systemd worker unit",
    "service": "Show or change systemd boot state",
    "stop": "Stop the worker quickly",
    "restart": "Stop and start the worker",
    "logs": "Show lines from forward-run.log",
    "prune-logs": "Prune old block logs",
    "alert": "Telegram alert notifications",
    "backup": "Backup configuration, archives and verification",
    "install": "Install env, token, systemd unit and linger",
    "bootstrap": "Export source, build signatures/blocks",
    "deploy": "Deploy or configure a runtime",
    "tune": "Show or change tdl upload tuning",
    "bench": "Show throughput statistics from completed blocks",
    "tui": "Open the interactive TUI",
    "verify-topic": "Verify a destination topic",
    "repair-topic": "Resend missing messages in a topic",
    "deep-verify": "Compare source and destination files by SHA-256",
    "reset-topic": "Delete and recreate a destination topic",
    "retry": "Retry auth-failed blocks",
}

DESCRIPTIONS = {
    **SUMMARIES,
    "login": "Interactive tdl login wrapper",
    "alert": "Evaluate alert rules and manage the alert timer",
    "backup": "Configure, create and verify CloneGram data backups",
}


def _help(monkeypatch, capsys, *argv):
    monkeypatch.setattr(cli.config, "load_env_file", lambda: None)
    with pytest.raises(SystemExit) as exc:
        cli.main(list(argv))
    assert exc.value.code == 0
    return capsys.readouterr().out


def test_root_help_is_english_and_lists_commands(monkeypatch, capsys):
    out = _help(monkeypatch, capsys, "--help")
    assert "CloneGram: resumable Telegram channel/group clone tool" in out
    assert "Examples:" in out
    assert "clonegram bootstrap --dry-run --size 2GiB" in out
    for command in COMMANDS:
        assert command in out
    assert "uso:" not in out
    assert "Exemplos" not in out


@pytest.mark.parametrize("command", COMMANDS)
def test_every_command_help_is_english(monkeypatch, capsys, command):
    out = _help(monkeypatch, capsys, command, "--help")
    assert "usage:" in out
    assert DESCRIPTIONS[command] in out
    assert "uso:" not in out
    assert "Exemplos" not in out


def test_main_command_help_has_options_and_examples(monkeypatch, capsys):
    bootstrap = _help(monkeypatch, capsys, "bootstrap", "--help")
    assert "target block size" in bootstrap
    assert "Examples:" in bootstrap
    assert "clonegram bootstrap --split --size 2GiB --content-aware" in bootstrap

    login = _help(monkeypatch, capsys, "login", "--help")
    assert "Interactive tdl login wrapper" in login
    assert "QR Code" in login
    assert "--type" in login

    tune = _help(monkeypatch, capsys, "tune", "--help")
    assert "tdl threads (1-16)" in tune
    assert "concurrent forward limit (1-8)" in tune
    assert "Examples:" in tune

    logs = _help(monkeypatch, capsys, "logs", "--help")
    assert "follow new log lines" in logs
    assert "number of lines" in logs


def test_nested_command_help_is_english(monkeypatch, capsys):
    backup = _help(monkeypatch, capsys, "backup", "--help")
    assert "Configure, create and verify CloneGram data backups." in backup
    assert "Examples:" in backup
    assert "verify" in backup

    setup = _help(monkeypatch, capsys, "backup", "setup", "--help")
    assert "backup destination directory" in setup
    assert "exclude full-raw.json from archives" in setup

    alert = _help(monkeypatch, capsys, "alert", "check", "--help")
    assert "Evaluate alert rules and send notifications" in alert
    assert "print the alert message without sending" in alert


def test_man_page_is_english_and_covers_commands():
    text = MAN_PAGE.read_text(encoding="utf-8")
    assert text.startswith('.TH CLONEGRAM 1 "December 2026"')
    for section in (
        ".SH NAME",
        ".SH SYNOPSIS",
        ".SH DESCRIPTION",
        ".SH COMMANDS",
        ".SH EXAMPLES",
        ".SH FILES",
        ".SH SEE ALSO",
    ):
        assert section in text
    for command in COMMANDS:
        assert f".SS {command}" in text
    for nested in (
        "alert check",
        "alert setup",
        "backup setup",
        "backup verify",
    ):
        assert nested in text
    assert "resumable Telegram channel and group clone tool" in text
