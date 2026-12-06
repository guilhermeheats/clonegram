from clonegram import paths


def test_part_path(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "BASE", str(tmp_path))
    assert paths.part_path(10, "001.json") == str(tmp_path / "parts2/10/001.json")
