import argparse
from pathlib import Path

import pytest

from clonegram import __version__, cli

ROOT = Path(__file__).resolve().parents[1]
MAN_PAGE = ROOT / "docs" / "clonegram.1"

COMMANDS = [
    "help",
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
    "migrate-xdg",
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
    "help": "Show help for a command",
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
    "install": "Install env, token, local wrapper, systemd unit and linger",
    "migrate-xdg": "Migrate legacy data/config paths to XDG directories",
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
    "help": "Show root help or the help of a command",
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


def test_root_help_uses_git_style_usage_without_choice_lists(monkeypatch, capsys):
    out = _help(monkeypatch, capsys, "-h")
    lines = out.splitlines()
    assert lines[0] == (
        "usage: clonegram [-h | --help] [-v | --version] <command> [<args>]"
    )
    assert "{help," not in out
    assert all(not line.strip().startswith("{") for line in lines)
    assert any(
        line.startswith("  help ") and "Show help for a command" in line
        for line in lines
    )
    assert "commands:" in lines


@pytest.mark.parametrize(
    ("path", "usage_line", "action"),
    [
        (
            ("backup",),
            "usage: clonegram backup [-h | --help] <action> [<args>]",
            "setup",
        ),
        (
            ("alert",),
            "usage: clonegram alert [-h | --help] <action> [<args>]",
            "check",
        ),
    ],
)
def test_nested_help_uses_git_style_usage_without_choice_lists(
    monkeypatch, capsys, path, usage_line, action
):
    out = _help(monkeypatch, capsys, *path, "-h")
    lines = out.splitlines()
    assert lines[0] == usage_line
    assert f"{{{action}," not in out
    assert all(not line.strip().startswith("{") for line in lines)
    assert any(line.startswith(f"  {action} ") for line in lines)


@pytest.mark.parametrize("flag", ["-v", "--version"])
def test_cli_version_flag(monkeypatch, capsys, flag):
    code, out, err = _run_cli(monkeypatch, capsys, flag)
    assert code == 0
    assert err == ""
    assert out == f"clonegram {__version__}\n"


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
    for flag in ("--last", "--grep", "--level", "--errors"):
        assert flag in logs


def _run_cli(monkeypatch, capsys, *argv):
    monkeypatch.setattr(cli.config, "load_env_file", lambda: None)
    try:
        code = cli.main(list(argv))
    except SystemExit as exc:
        code = exc.code
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def _invoke(monkeypatch, capsys, *argv):
    code, out, err = _run_cli(monkeypatch, capsys, *argv)
    assert code == 0
    return code, out, err


def test_all_subparsers_have_expected_prog(monkeypatch, capsys):
    parser = cli.build_parser()
    for path, sub in _walk_parsers(parser):
        assert sub.prog == "clonegram " + " ".join(path)
        out = _help(monkeypatch, capsys, *path, "--help")
        assert out.startswith(f"usage: {sub.prog}")


def test_help_command_matches_dash_h_and_double_dash_help(monkeypatch, capsys):
    code, out, err = _invoke(monkeypatch, capsys, "help")
    assert code == 0
    assert err == ""
    assert out == _help(monkeypatch, capsys, "-h")
    assert out == _help(monkeypatch, capsys, "--help")


@pytest.mark.parametrize(
    "target",
    [
        ["status"],
        ["bootstrap"],
        ["logs"],
        ["alert", "check"],
        ["backup", "setup"],
        ["backup", "verify"],
    ],
)
def test_help_command_matches_target_help(monkeypatch, capsys, target):
    code, out, err = _invoke(monkeypatch, capsys, "help", *target)
    assert code == 0
    assert err == ""
    assert out == _help(monkeypatch, capsys, *target, "--help")


def test_help_command_covers_all_parsers(monkeypatch, capsys):
    parser = cli.build_parser()
    for path, _sub in _walk_parsers(parser):
        code, out, err = _invoke(monkeypatch, capsys, "help", *path)
        assert code == 0
        assert err == ""
        assert out == _help(monkeypatch, capsys, *path, "--help")


def test_help_command_help_and_invalid_targets(monkeypatch, capsys):
    code, out, err = _invoke(monkeypatch, capsys, "help", "--help")
    assert code == 0
    assert err == ""
    assert out == _help(monkeypatch, capsys, "help", "--help")

    code, out, err = _invoke(monkeypatch, capsys, "help", "help")
    assert code == 0
    assert err == ""
    assert out == _help(monkeypatch, capsys, "help", "--help")

    code, out, err = _run_cli(monkeypatch, capsys, "help", "nope")
    assert code == 1
    assert out == ""
    assert err == (
        "clonegram: 'nope' is not a clonegram command. See 'clonegram --help'.\n"
    )

    code, out, err = _run_cli(monkeypatch, capsys, "help", "backup", "nope")
    assert code == 1
    assert out == ""
    assert err == (
        "clonegram backup: 'nope' is not a clonegram backup command. "
        "See 'clonegram backup --help'.\n"
    )

    code, out, err = _run_cli(monkeypatch, capsys, "help", "help", "backup")
    assert code == 2
    assert out == ""
    assert "usage: clonegram help" in err
    assert "unrecognized arguments: backup" in err


def test_invalid_command_uses_stderr_without_usage(monkeypatch, capsys):
    code, out, err = _run_cli(monkeypatch, capsys, "sd")
    assert code == 1
    assert out == ""
    assert err == (
        "clonegram: 'sd' is not a clonegram command. See 'clonegram --help'.\n"
    )


def test_invalid_command_suggests_similar_command(monkeypatch, capsys):
    code, out, err = _run_cli(monkeypatch, capsys, "backp")
    assert code == 1
    assert out == ""
    assert err == (
        "clonegram: 'backp' is not a clonegram command. "
        "See 'clonegram --help'.\n"
        "\n"
        "The most similar command is\n"
        "\tbackup\n"
    )

    code, out, err = _run_cli(monkeypatch, capsys, "statu")
    assert code == 1
    assert out == ""
    assert err == (
        "clonegram: 'statu' is not a clonegram command. "
        "See 'clonegram --help'.\n"
        "\n"
        "The most similar commands are\n"
        "\tstatus\n"
        "\tstart\n"
        "\trestart\n"
    )


def test_invalid_nested_command_uses_scoped_message(monkeypatch, capsys):
    code, out, err = _run_cli(monkeypatch, capsys, "backup", "stat")
    assert code == 1
    assert out == ""
    assert err == (
        "clonegram backup: 'stat' is not a clonegram backup command. "
        "See 'clonegram backup --help'.\n"
        "\n"
        "The most similar command is\n"
        "\tstatus\n"
    )

    code, out, err = _run_cli(monkeypatch, capsys, "alert", "sd")
    assert code == 1
    assert out == ""
    assert err == (
        "clonegram alert: 'sd' is not a clonegram alert command. "
        "See 'clonegram alert --help'.\n"
    )

    code, out, err = _run_cli(monkeypatch, capsys, "help", "backup", "stat")
    assert code == 1
    assert out == ""
    assert err == (
        "clonegram backup: 'stat' is not a clonegram backup command. "
        "See 'clonegram backup --help'.\n"
        "\n"
        "The most similar command is\n"
        "\tstatus\n"
    )


def test_invalid_command_with_argparse_like_text(monkeypatch, capsys):
    code, out, err = _run_cli(monkeypatch, capsys, "foo (choose from bar")
    assert code == 1
    assert out == ""
    assert err == (
        "clonegram: 'foo (choose from bar' is not a clonegram command. "
        "See 'clonegram --help'.\n"
    )


def test_help_invalid_option_like_target(monkeypatch, capsys):
    code, out, err = _run_cli(monkeypatch, capsys, "help", "--", "--help")
    assert code == 1
    assert out == ""
    assert err == (
        "clonegram: '--help' is not a clonegram command. "
        "See 'clonegram --help'.\n"
        "\n"
        "The most similar command is\n"
        "\thelp\n"
    )

    code, out, err = _run_cli(monkeypatch, capsys, "help", "backup", "--", "-h")
    assert code == 1
    assert out == ""
    assert err == (
        "clonegram backup: '-h' is not a clonegram backup command. "
        "See 'clonegram backup --help'.\n"
    )


def test_help_extra_tokens_keep_argparse_error(monkeypatch, capsys):
    for target in (["status", "nope"], ["backup", "setup", "nope"]):
        code, out, err = _run_cli(monkeypatch, capsys, "help", *target)
        assert code == 2
        assert out == ""
        assert "usage: clonegram" in err
        assert "error:" in err


def test_non_command_errors_keep_argparse_format(monkeypatch, capsys):
    code, out, err = _run_cli(monkeypatch, capsys, "service", "foo")
    assert code == 2
    assert out == ""
    assert "usage: clonegram service" in err
    assert "argument action: invalid choice" in err

    code, out, err = _run_cli(monkeypatch, capsys, "login", "--type", "invalid")
    assert code == 2
    assert out == ""
    assert "usage: clonegram login" in err
    assert "argument --type: invalid choice" in err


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
    assert ".SS help [COMMAND...]" in text
    assert "clonegram \\-v" in text
    assert "clonegram help bootstrap" in text
    assert "resumable Telegram channel and group clone tool" in text
    assert "prints an English description; some commands include examples" in text
    assert "prints English descriptions and examples" not in text


def _walk_parsers(parser, prefix=()):
    for action in parser._actions:
        if not isinstance(action, argparse._SubParsersAction):
            continue
        for name, sub in action.choices.items():
            path = prefix + (name,)
            yield path, sub
            yield from _walk_parsers(sub, path)


def test_all_commands_and_options_appear_in_help_and_man(monkeypatch, capsys):
    parser = cli.build_parser()
    man = MAN_PAGE.read_text(encoding="utf-8").replace("\\-", "-")
    for path, sub in _walk_parsers(parser):
        out = _help(monkeypatch, capsys, *path, "--help")
        assert " ".join(path) in man
        for action in sub._actions:
            for option in action.option_strings:
                if option.startswith("--"):
                    assert option in out, (path, option)
                    assert option in man, (path, option)
            if not action.option_strings and not isinstance(
                action, argparse._SubParsersAction
            ):
                assert action.dest.lower() in out.lower(), (path, action.dest)
                assert action.dest.lower() in man.lower(), (path, action.dest)
        if len(path) == 1:
            assert path[0] in man


def test_parser_preserves_compatibility_invariants():
    parser = cli.build_parser()
    args = parser.parse_args(["service"])
    assert args.action == "status"
    assert args.now is False
    assert args.func is cli.cmd_service

    args = parser.parse_args(["bootstrap"])
    assert args.split is None
    assert args.size is None
    assert args.func is cli.cmd_bootstrap

    args = parser.parse_args(["login", "--type", "code"])
    assert args.type == "code"
    assert args.force is False
    assert args.func is cli.cmd_login

    args = parser.parse_args(["logs"])
    assert args.n == 20
    assert args.follow is False
    assert args.last is None
    assert args.grep is None
    assert args.level is None
    assert args.errors is False

    args = parser.parse_args(["prune-logs"])
    assert args.days == 3
    assert args.compress_after_days is None
    assert args.max_bytes is None
    args = parser.parse_args(
        ["prune-logs", "--compress-after-days", "2", "--max-bytes", "1GiB"]
    )
    assert args.compress_after_days == 2
    assert args.max_bytes == 1 << 30
    with pytest.raises(SystemExit):
        parser.parse_args(["prune-logs", "--max-bytes", "not-a-size"])

    args = parser.parse_args(["deep-verify", "7"])
    assert (args.sid, args.max_mb, args.limit) == (7, 200, 5)
    assert args.all is False
    assert args.yes is False

    args = parser.parse_args(["install"])
    assert args.tmp_mode == "auto"
    assert args.unit_name == "clonegram.service"

    args = parser.parse_args(["migrate-xdg"])
    assert args.dry_run is False
    assert args.yes is False
    assert args.keep_legacy is False
    assert args.func is cli.cmd_migrate_xdg

    args = parser.parse_args(["backup", "setup"])
    assert args.dir is None
    assert args.keep is None
    assert args.enable is False
    assert args.func is cli.cmd_backup_setup

    with pytest.raises(SystemExit):
        parser.parse_args(["retry"])
    with pytest.raises(SystemExit):
        parser.parse_args(["login", "--type", "invalid"])


def _flat(text):
    return " ".join(text.split())


def test_man_page_roff_structure_and_defaults(monkeypatch, capsys):
    lines = MAN_PAGE.read_text(encoding="utf-8").splitlines()
    for index, line in enumerate(lines):
        if line == ".TP":
            assert index + 1 < len(lines)
            assert lines[index + 1].startswith(".")
            if index + 2 < len(lines):
                assert not lines[index + 2].startswith("[")
    man_flat = _flat(MAN_PAGE.read_text(encoding="utf-8").replace("\\-", "-"))
    assert (
        "backup setup [--dir DIR] [--enable|--disable] [--keep N] "
        "[--include-raw|--no-include-raw]"
    ) in man_flat

    bootstrap = _flat(_help(monkeypatch, capsys, "bootstrap", "--help"))
    assert "default: 2GiB" in bootstrap
    logs = _flat(_help(monkeypatch, capsys, "logs", "--help"))
    assert "default: 20" in logs
    prune = _flat(_help(monkeypatch, capsys, "prune-logs", "--help"))
    assert "default: 1" in prune
    assert "default: 512MiB" in prune
    assert "default: 512MiB" in man_flat
    backup_setup = _flat(_help(monkeypatch, capsys, "backup", "setup", "--help"))
    assert "default: 14" in backup_setup
    assert "$XDG_DATA_HOME/clonegram-backups" in backup_setup
    install = _flat(_help(monkeypatch, capsys, "install", "--help"))
    assert "default: auto" in install
    deep = _flat(_help(monkeypatch, capsys, "deep-verify", "--help"))
    assert "does not prompt" in deep
    assert "default: 200" in deep
    assert "default: 5" in deep

    man = MAN_PAGE.read_text(encoding="utf-8")
    assert "does not prompt" in man
    assert "default: 2GiB" in man
    assert "default: auto" in man
    assert "$XDG_DATA_HOME/clonegram-backups" in man
