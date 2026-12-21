import io
import json
import urllib.error
import urllib.parse

from clonegram.telegram import bot as bot_module
from clonegram.telegram.bot import Bot, redact_token


def test_redact_token_masks_raw_and_encoded():
    token = "123:abc_DEF-x"
    encoded = urllib.parse.quote(token, safe="")
    text = f"url=https://api.telegram.org/bot{token}/getMe?q={encoded}"
    redacted = redact_token(text, token)
    assert token not in redacted
    assert encoded not in redacted
    assert "bot***" in redacted


def test_bot_call_redacts_token_in_exception(monkeypatch):
    token = "123:SECRET"

    def fail(_req, timeout=30):
        raise urllib.error.URLError(
            f"<urlopen error for https://api.telegram.org/bot{token}/getMe>"
        )

    monkeypatch.setattr(bot_module.urllib.request, "urlopen", fail)
    result = Bot(token, 1).get_me()
    assert result["ok"] is False
    assert token not in result["description"]
    assert "***" in result["description"]


def test_bot_call_redacts_http_error_description(monkeypatch):
    token = "123:SECRET"
    payload = json.dumps(
        {"ok": False, "description": f"bad {token} for bot{token}"}
    ).encode("utf-8")

    def fail(req, timeout=30):
        raise urllib.error.HTTPError(
            req.full_url, 401, "Unauthorized", {}, io.BytesIO(payload)
        )

    monkeypatch.setattr(bot_module.urllib.request, "urlopen", fail)
    result = Bot(token, 1).call("getMe")
    assert result["ok"] is False
    assert token not in result["description"]
    assert "***" in result["description"]


def test_bot_call_http_error_invalid_body(monkeypatch):
    def fail(req, timeout=30):
        raise urllib.error.HTTPError(
            req.full_url, 500, "server", {}, io.BytesIO(b"not json")
        )

    monkeypatch.setattr(bot_module.urllib.request, "urlopen", fail)
    assert Bot("123:SECRET", 1).get_me() == {
        "ok": False,
        "description": "http error",
    }
