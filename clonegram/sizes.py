import re

FACTORS = {
    "": 1,
    "b": 1,
    "k": 1 << 10,
    "kb": 1 << 10,
    "kib": 1 << 10,
    "m": 1 << 20,
    "mb": 1 << 20,
    "mib": 1 << 20,
    "g": 1 << 30,
    "gb": 1 << 30,
    "gib": 1 << 30,
    "t": 1 << 40,
    "tb": 1 << 40,
    "tib": 1 << 40,
}

RE = re.compile(r"^\s*(\d+(?:[.,]\d+)?)\s*([a-zA-Z]*)\s*$")


def parse_size(text, allow_zero=False):
    """Convert '2GiB', '2G', '512MiB' to bytes (G = GiB, binary)."""
    match = RE.match(str(text or ""))
    if not match:
        raise ValueError(f"invalid size: {text!r}")
    number = float(match.group(1).replace(",", "."))
    unit = match.group(2).lower()
    if unit not in FACTORS:
        raise ValueError(f"invalid unit: {match.group(2)!r}")
    try:
        value = int(round(number * FACTORS[unit]))
    except (OverflowError, ValueError) as exc:
        raise ValueError("size out of range") from exc
    if value <= 0:
        if allow_zero and value == 0:
            return 0
        raise ValueError("size must be > 0")
    return value


def format_size(value):
    for label, factor in (
        ("TiB", 1 << 40),
        ("GiB", 1 << 30),
        ("MiB", 1 << 20),
        ("KiB", 1 << 10),
    ):
        if value >= factor:
            scaled = value / factor
            if scaled == int(scaled):
                return f"{int(scaled)}{label}"
            return f"{scaled:.1f}{label}"
    return f"{int(value)}B"
