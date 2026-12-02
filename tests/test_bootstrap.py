import pytest

from tgclone.bootstrap import _changed_sids, _topics_ready, block_bytes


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


def test_topics_ready():
    manifest = [{"sid": 1, "name": "001.json"}, {"sid": 2, "name": "001.json"}]
    assert not _topics_ready(manifest, {"1": {"thread_id": 10}})
    assert _topics_ready(manifest, {"1": {"thread_id": 10}, "2": {"thread_id": 11}})
    assert not _topics_ready([], {})
    assert not _topics_ready(manifest, [])


def test_changed_sids_detects_content_change():
    old = [{"sid": 1, "name": "001.json", "count": 2, "bytes": 10, "sha256": "a"}]
    new = [{"sid": 1, "name": "001.json", "count": 3, "bytes": 10, "sha256": "b"}]
    assert _changed_sids(old, new) == {1}
    assert _changed_sids(old, old) == set()
    assert _changed_sids([], new) == {1}
    assert _changed_sids(old, []) == {1}
