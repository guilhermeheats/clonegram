import pytest

from clonegram.sizes import format_size, parse_size


@pytest.mark.parametrize(
    "text,expected",
    [
        ("2GiB", 2 << 30),
        ("2G", 2 << 30),
        ("2g", 2 << 30),
        ("512MiB", 512 << 20),
        ("512M", 512 << 20),
        ("1.5G", (1 << 30) + (512 << 20)),
        ("1,5GiB", (1 << 30) + (512 << 20)),
        ("1024MiB", 1 << 30),
        ("1000000", 1000000),
        (" 2 GiB ", 2 << 30),
    ],
)
def test_parse_size(text, expected):
    assert parse_size(text) == expected


@pytest.mark.parametrize("text", ["", "abc", "2XB", "0", "-1G", "1.2.3G"])
def test_parse_size_invalid(text):
    with pytest.raises(ValueError):
        parse_size(text)


def test_parse_size_rejects_huge_values():
    with pytest.raises(ValueError):
        parse_size("9" * 400, allow_zero=True)


def test_parse_size_allows_zero_when_requested():
    assert parse_size("0", allow_zero=True) == 0
    assert parse_size("0B", allow_zero=True) == 0
    assert parse_size("1.5GiB", allow_zero=True) == (1 << 30) + (512 << 20)


def test_format_size():
    assert format_size(2 << 30) == "2GiB"
    assert format_size((1 << 30) + (512 << 20)) == "1.5GiB"
    assert format_size(512 << 20) == "512MiB"
    assert format_size(1536) == "1.5KiB"
    assert format_size(10) == "10B"
