from clonegram.worker import choose_tmp


def test_disk_mode():
    assert choose_tmp("disk", 10, 10**9, 10**9) == (False, False)


def test_tmpfs_ok():
    assert choose_tmp("tmpfs", 10, 10**9, 0) == (True, False)


def test_tmpfs_insufficient():
    assert choose_tmp("tmpfs", 10**9, 10**6, 10**9) == (True, True)


def test_tmpfs_uses_block_total():
    assert choose_tmp("tmpfs", 10, 10**6, 10**9, block_bytes=2 * 10**6) == (
        True,
        True,
    )
    assert choose_tmp("tmpfs", 10, 10**8, 10**9, block_bytes=1000) == (
        True,
        False,
    )


def test_auto_ok():
    assert choose_tmp("auto", 10, 10**9, 2 << 30) == (True, False)


def test_auto_big_file_goes_to_disk():
    assert choose_tmp("auto", 200 << 20, 10**9, 10**9) == (False, False)


def test_auto_low_memory_goes_to_disk():
    assert choose_tmp("auto", 10, 10**9, 0) == (False, False)


def test_auto_medium_file_uses_ram_by_default():
    assert choose_tmp("auto", 200 << 20, 4 << 30, 8 << 30) == (True, False)


def test_auto_respects_custom_ram_limit():
    assert choose_tmp("auto", 200 << 20, 4 << 30, 8 << 30, ram_limit=100 << 20) == (
        False,
        False,
    )


def test_auto_requires_memory_headroom():
    assert choose_tmp("auto", 762 << 20, 4 << 30, 2 << 30, ram_limit=1 << 30) == (
        False,
        False,
    )
    assert choose_tmp("auto", 762 << 20, 4 << 30, 3 << 30, ram_limit=1 << 30) == (
        True,
        False,
    )
