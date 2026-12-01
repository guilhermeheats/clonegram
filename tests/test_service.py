from tgclone import paths, service


def test_pause_resume_files(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "PAUSE", str(tmp_path / "pause"))
    monkeypatch.setattr(paths, "PAUSED", str(tmp_path / "paused"))

    service.request_pause()
    assert (tmp_path / "pause").exists()
    service.resume()
    assert not (tmp_path / "pause").exists()


def test_pause_and_wait_not_running(monkeypatch):
    monkeypatch.setattr(service, "running", lambda: False)
    assert service.pause_and_wait() is False
