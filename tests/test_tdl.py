import subprocess

from tgclone.telegram import tdl


def _timeout(*args, **kwargs):
    raise subprocess.TimeoutExpired(cmd=args[0] if args else "tdl", timeout=1)


def test_export_topic_timeout(monkeypatch):
    monkeypatch.setattr(tdl.subprocess, "run", _timeout)
    result = tdl.export_topic(1, 2, "/tmp/out", timeout=1)
    assert result.returncode == 124


def test_download_timeout(monkeypatch):
    monkeypatch.setattr(tdl.subprocess, "run", _timeout)
    result = tdl.download("https://example.invalid", "/tmp/out", timeout=1)
    assert result.returncode == 124


def test_chat_ls_timeout(monkeypatch, tmp_path):
    monkeypatch.setattr(tdl.subprocess, "run", _timeout)
    result = tdl.chat_ls(str(tmp_path / "chats.json"), timeout=1)
    assert result.returncode == 124
