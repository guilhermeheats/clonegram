from pairing import pair

A = ("a", "", 1)
B = ("b", "", 2)
X = ("x", "", 9)


def test_clean():
    assert pair([(A, 1)], [(A, 10)]) == ([], [])


def test_missing():
    assert pair([(A, 1), (B, 2)], [(A, 10)]) == ([2], [])


def test_extra():
    assert pair([(A, 1)], [(A, 10), (X, 11)]) == ([], [11])


def test_duplicate():
    assert pair([(A, 1)], [(A, 10), (A, 11)]) == ([], [11])


def test_same_signature_pairs_by_count():
    expected = [(A, 1), (A, 2)]
    found = [(A, 10)]
    assert pair(expected, found) == ([2], [])


def test_empty():
    assert pair([], []) == ([], [])
