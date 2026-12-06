from clonegram import verify


def test_report_ok():
    data = {
        "pending": 0,
        "expected": [(("a", "", 1), 1)],
        "found": [(("a", "", 1), 10)],
        "missing": [],
        "extra": [],
        "unknown": 0,
    }
    assert verify.report(data) == 0


def test_report_missing():
    data = {
        "pending": 0,
        "expected": [(("a", "", 1), 1)],
        "found": [],
        "missing": [1],
        "extra": [],
        "unknown": 0,
    }
    assert verify.report(data) == 2


def test_report_pending():
    assert verify.report({"pending": 2}) == 3
