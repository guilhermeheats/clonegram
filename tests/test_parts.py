from tgclone.parts import build_units, pack_units


def test_album_stays_together():
    items = [(1, 1, None), (2, 2, 99), (3, 3, 99), (4, 4, None)]
    units = build_units(items)
    assert [len(u[1]) for u in units] == [1, 2, 1]


def test_album_does_not_split_across_parts():
    items = [(1, 1, None), (2, 1, 7), (3, 1, 7), (4, 1, None)]
    parts = pack_units(build_units(items), max_msgs=2, max_bytes=10**9)
    assert [len(chunk) for chunk, _ in parts] == [1, 2, 1]


def test_pack_respects_msg_limit():
    items = [(i, 1, None) for i in range(10)]
    parts = pack_units(build_units(items), max_msgs=4, max_bytes=10**9)
    assert [len(chunk) for chunk, _ in parts] == [4, 4, 2]


def test_pack_respects_byte_limit():
    parts = pack_units(
        build_units([(1, 6, None), (2, 6, None)]), max_msgs=100, max_bytes=10
    )
    assert [len(chunk) for chunk, _ in parts] == [1, 1]
    assert [nbytes for _, nbytes in parts] == [6, 6]


def test_album_larger_than_limit_goes_alone():
    items = [(1, 10, 7), (2, 10, 7), (3, 1, None)]
    parts = pack_units(build_units(items), max_msgs=100, max_bytes=15)
    assert [len(chunk) for chunk, _ in parts] == [2, 1]


def test_empty():
    assert pack_units(build_units([])) == []
