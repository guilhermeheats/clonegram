from clonegram.reset import remove_sid


def test_remove_sid_keeps_others():
    state = {
        "10:001.json": {"status": "done"},
        "10:002.json": {"status": "done"},
        "20:001.json": {"status": "done"},
    }
    assert remove_sid(state, 10) == {"20:001.json": {"status": "done"}}


def test_remove_sid_no_match():
    state = {"20:001.json": {"status": "done"}}
    assert remove_sid(state, 10) == state
