import os
import sys
from importlib import resources
from pathlib import Path

MISSING_UNIT_MARKERS = (
    "not loaded",
    "does not exist",
    "no such file",
    "not found",
)


def locale_env():
    env = os.environ.copy()
    env["LC_ALL"] = "C"
    env["LANG"] = "C"
    return env


def template(name):
    return resources.files("clonegram").joinpath("templates", name)


def read_template(path):
    if hasattr(path, "read_text"):
        try:
            return path.read_text(encoding="utf-8")
        except TypeError:
            return path.read_text()
    return Path(path).read_text(encoding="utf-8")


def escape_value(value, label="value"):
    text = str(value)
    if any(char in text for char in ("\n", "\r", "\0")):
        raise ValueError(f"{label} contains a control character")
    return text.replace("%", "%%")


def env_assignment(key, value, label="value"):
    text = str(value)
    escaped = escape_value(text, label)
    if any(char.isspace() or char in '"\\' for char in text):
        quoted = escaped.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{key}={quoted}"'
    return f"{key}={escaped}"


def render_unit_text(path, repo, base, days=None, python=None):
    text = read_template(path)
    repo_safe = escape_value(repo, "repo")
    base_safe = escape_value(base, "base")
    python_safe = escape_value(python or sys.executable, "python")
    text = text.replace(
        "WorkingDirectory=%h/Projects/clonegram", f"WorkingDirectory={repo_safe}"
    )
    text = text.replace(
        "Environment=CLONEGRAM_DIR=%h/Projects/clonegram",
        f"Environment={env_assignment('CLONEGRAM_DIR', base, 'base')}",
    )
    text = text.replace(
        "StandardOutput=append:%h/Projects/clonegram",
        f"StandardOutput=append:{base_safe}",
    )
    text = text.replace(
        "StandardError=append:%h/Projects/clonegram",
        f"StandardError=append:{base_safe}",
    )
    text = text.replace("/usr/bin/python3", python_safe)
    if days is not None:
        if "{{DAYS}}" not in text:
            raise ValueError("template missing {{DAYS}}")
        text = text.replace("{{DAYS}}", escape_value(days, "days"))
    return text


def write_units(unit_dir, specs, repo, base, python=None):
    from .atomic import atomic_write_text

    os.makedirs(unit_dir, exist_ok=True)
    for name, template, days in specs:
        text = render_unit_text(
            template,
            repo,
            base,
            days=days,
            python=python,
        )
        atomic_write_text(os.path.join(unit_dir, name), text, mode=0o644)


def enable_timer(systemctl, timer_unit):
    ok, detail = systemctl("daemon-reload")
    if not ok:
        return False, f"daemon-reload: {detail}"
    ok, detail = systemctl("enable", "--now", timer_unit)
    if not ok:
        return False, f"enable timer: {detail}"
    return True, ""


def remove_units(systemctl, unit_dir, names, timer_unit):
    unit_files = [os.path.join(unit_dir, name) for name in names]
    if not any(os.path.exists(path) for path in unit_files):
        return []
    errors = []
    ok, detail = systemctl("disable", "--now", timer_unit)
    if not ok:
        low = (detail or "").lower()
        if not any(marker in low for marker in MISSING_UNIT_MARKERS):
            errors.append(f"disable timer: {detail}")
    for name in names:
        try:
            os.remove(os.path.join(unit_dir, name))
        except FileNotFoundError:
            pass
        except OSError as exc:
            errors.append(f"remove {name}: {exc}")
    ok, detail = systemctl("daemon-reload")
    if not ok:
        errors.append(f"daemon-reload: {detail}")
    return errors
