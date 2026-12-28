import os

import pytest

from clonegram import systemd_units


def test_render_unit_text_separates_repo_base_and_days(tmp_path):
    template = tmp_path / "unit.service"
    template.write_text(
        "\n".join(
            [
                "WorkingDirectory=%h/Projects/clonegram",
                "Environment=CLONEGRAM_DIR=%h/Projects/clonegram",
                "ExecStart=/usr/bin/python3 -m clonegram prune-logs --days {{DAYS}} -y",
            ]
        ),
        encoding="utf-8",
    )
    text = systemd_units.render_unit_text(
        str(template),
        "/repo",
        "/data",
        days=5,
        python="/usr/bin/python3.13",
    )
    assert "WorkingDirectory=/repo" in text
    assert "Environment=CLONEGRAM_DIR=/data" in text
    assert "ExecStart=/usr/bin/python3.13" in text
    assert "--days 5" in text


def test_render_unit_text_requires_days_placeholder(tmp_path):
    template = tmp_path / "bad.service"
    template.write_text("WorkingDirectory=%h/Projects/clonegram\n", encoding="utf-8")
    try:
        systemd_units.render_unit_text(str(template), "/repo", "/data", days=3)
    except ValueError as exc:
        assert "{{DAYS}}" in str(exc)
    else:
        raise AssertionError("should require {{DAYS}}")


def test_render_unit_text_rejects_newlines_and_escapes_percent(tmp_path):
    template = tmp_path / "unit.service"
    template.write_text(
        "WorkingDirectory=%h/Projects/clonegram\n"
        "Environment=CLONEGRAM_DIR=%h/Projects/clonegram\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError):
        systemd_units.render_unit_text(
            str(template), "/repo\nExecStart=/bin/false", "/data"
        )
    with pytest.raises(ValueError):
        systemd_units.render_unit_text(str(template), "/repo", "/data\x00")
    text = systemd_units.render_unit_text(str(template), "/repo%h", "/data%n")
    assert "WorkingDirectory=/repo%%h" in text
    assert "Environment=CLONEGRAM_DIR=/data%%n" in text


def test_write_units_creates_dir_and_files(tmp_path):
    template = tmp_path / "unit.timer"
    template.write_text("WorkingDirectory=%h/Projects/clonegram\n", encoding="utf-8")
    unit_dir = tmp_path / "units"
    systemd_units.write_units(
        str(unit_dir),
        (("a.timer", str(template), None),),
        "/repo",
        "/data",
    )
    assert (unit_dir / "a.timer").exists()
    assert "WorkingDirectory=/repo" in (unit_dir / "a.timer").read_text(
        encoding="utf-8"
    )


def test_enable_timer_calls_systemctl():
    calls = []

    def systemctl(*args):
        calls.append(args)
        return True, ""

    assert systemd_units.enable_timer(systemctl, "x.timer") == (True, "")
    assert calls == [
        ("daemon-reload",),
        ("enable", "--now", "x.timer"),
    ]


def test_enable_timer_errors_stop_sequence():
    calls = []

    def reload_fail(*args):
        calls.append(args)
        return False, "boom"

    ok, detail = systemd_units.enable_timer(reload_fail, "x.timer")
    assert ok is False
    assert detail == "daemon-reload: boom"
    assert calls == [("daemon-reload",)]

    calls.clear()

    def enable_fail(*args):
        calls.append(args)
        if args == ("daemon-reload",):
            return True, ""
        return False, "denied"

    ok, detail = systemd_units.enable_timer(enable_fail, "x.timer")
    assert ok is False
    assert detail == "enable timer: denied"
    assert calls == [("daemon-reload",), ("enable", "--now", "x.timer")]


def test_locale_env_forces_c_locale():
    env = systemd_units.locale_env()
    assert env["LC_ALL"] == "C"
    assert env["LANG"] == "C"


def test_remove_units_ignores_missing_unit_and_reports_errors(tmp_path):
    for name in ("x.service", "x.timer"):
        (tmp_path / name).write_text("x", encoding="utf-8")
    responses = iter([(False, "does not exist"), (True, ""), (True, "")])
    calls = []

    def systemctl(*args):
        calls.append(args)
        return next(responses)

    errors = systemd_units.remove_units(
        systemctl,
        str(tmp_path),
        ("x.service", "x.timer"),
        "x.timer",
    )
    assert errors == []
    assert not (tmp_path / "x.service").exists()
    assert not (tmp_path / "x.timer").exists()
    assert calls[0] == ("disable", "--now", "x.timer")
    assert calls[-1] == ("daemon-reload",)

    # Without unit files, remove_units is idempotent and does not call systemctl.
    calls.clear()
    errors = systemd_units.remove_units(
        lambda *args: calls.append(args) or (False, "boom"),
        str(tmp_path),
        ("x.service", "x.timer"),
        "x.timer",
    )
    assert errors == []
    assert calls == []

    (tmp_path / "missing.service").write_text("x", encoding="utf-8")
    responses = iter([(False, "boom"), (False, "reload boom")])
    errors = systemd_units.remove_units(
        lambda *args: next(responses),
        str(tmp_path),
        ("missing.service",),
        "x.timer",
    )
    assert "disable timer: boom" in errors
    assert "daemon-reload: reload boom" in errors
    assert os.path.exists(tmp_path)
