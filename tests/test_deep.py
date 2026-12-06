from clonegram.deep import select

A = ("a", "", 10)
B = ("b", "", 30)
P = ("photo", "", 0)
BIG = ("big", "", 100)


def test_select_documents_only_and_max():
    expected = [(A, 1), (P, 2), (BIG, 3)]
    found = [(A, 10), (P, 20), (BIG, 30)]
    assert select(expected, found, max_bytes=50, limit=5) == [(1, 10, 10)]


def test_select_limit_and_order():
    expected = [(A, 1), (B, 2)]
    found = [(A, 10), (B, 20)]
    assert select(expected, found, max_bytes=100, limit=1) == [(2, 20, 30)]
    assert select(expected, found, max_bytes=100, limit=1, all_=True) == [
        (2, 20, 30),
        (1, 10, 10),
    ]


def test_select_ignores_unmatched():
    expected = [(A, 1)]
    found = []
    assert select(expected, found, max_bytes=100, limit=5) == []
