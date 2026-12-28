import os
import re

from . import config

DEFAULTS = {"threads": 16, "pool": 16, "delay": "200ms", "limit": 2}
LIMITS = {"threads": (1, 16), "pool": (1, 64), "limit": (1, 8)}
DELAY_RE = re.compile(r"^(0|\d+(ms|s|m|h))$")
ENV = {
    "threads": "CLONEGRAM_TDL_THREADS",
    "pool": "CLONEGRAM_TDL_POOL",
    "delay": "CLONEGRAM_TDL_DELAY",
    "limit": "CLONEGRAM_TDL_LIMIT",
}


class TuningError(ValueError):
    pass


def _coerce_int(key, raw):
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        raise TuningError(f"invalid {ENV[key]}: {raw!r}") from None
    low, high = LIMITS[key]
    if not low <= value <= high:
        raise TuningError(f"{ENV[key]} out of range {low}..{high}: {value}")
    return value


def _coerce_delay(raw):
    value = str(raw).strip()
    if not DELAY_RE.match(value):
        raise TuningError(f"invalid {ENV['delay']}: {value!r} (use 0, 200ms, 1s, 2m)")
    return value


def coerce(key, raw):
    if key == "delay":
        return _coerce_delay(raw)
    return _coerce_int(key, raw)


def validate(values):
    merged = dict(DEFAULTS)
    merged.update({key: value for key, value in values.items() if key in DEFAULTS})
    return {key: coerce(key, merged[key]) for key in DEFAULTS}


def effective(env=None):
    """Effective values (env > defaults) and problems found.

    Never raises: an invalid key falls back to the default and goes into
    ``problems``.
    """
    source = os.environ if env is None else env
    values = dict(DEFAULTS)
    problems = []
    for key, name in ENV.items():
        raw = source.get(name)
        if raw is None or str(raw).strip() == "":
            continue
        try:
            values[key] = coerce(key, raw)
        except TuningError as exc:
            problems.append(str(exc))
    return values, problems


def file_values(path=None):
    """Only the tuning keys present in the env file."""
    path = path or config.env_file_path()
    found = {}
    try:
        with open(path, encoding="utf-8") as f:
            lines = f.readlines()
    except OSError:
        return found
    for line in lines:
        key = line.strip().partition("=")[0].strip()
        if key in ENV.values():
            found[key] = line.strip().partition("=")[2].strip()
    return found


def write_file(values, path=None):
    values = validate(values)
    updates = {ENV[key]: str(values[key]) for key in DEFAULTS}
    return config.update_env(updates, path=path)


def reset_file(path=None):
    return config.update_env({}, remove=tuple(ENV.values()), path=path)


def label(values):
    values = validate(values)
    return f"{values['threads']}/{values['pool']}/{values['delay']}/{values['limit']}"
