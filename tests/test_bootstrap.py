import pytest

from tgclone.bootstrap import block_bytes


def test_block_bytes_gb():
    assert block_bytes(1, 0) == 1 << 30


def test_block_bytes_mb():
    assert block_bytes(0, 500) == 500 << 20


def test_block_bytes_mixed():
    assert block_bytes(1, 512) == (1 << 30) + (512 << 20)


def test_block_bytes_zero():
    with pytest.raises(SystemExit):
        block_bytes(0, 0)


def test_block_bytes_negative():
    with pytest.raises(SystemExit):
        block_bytes(-1, 0)
