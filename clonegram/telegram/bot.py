import json
import urllib.error
import urllib.parse
import urllib.request


class Bot:
    def __init__(self, token, chat_id=None, timeout=30):
        self.token = token.strip()
        self.chat_id = str(chat_id) if chat_id else None
        self.timeout = timeout

    @classmethod
    def from_file(cls, path, chat_id=None):
        with open(path, encoding="utf-8") as f:
            return cls(f.read(), chat_id)

    def call(self, method, params=None):
        data = urllib.parse.urlencode(params or {}).encode()
        url = f"https://api.telegram.org/bot{self.token}/{method}"
        req = urllib.request.Request(url, data=data)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return json.loads(resp.read().decode())
        except urllib.error.HTTPError as e:
            try:
                return json.loads(e.read().decode())
            except Exception:
                return {"ok": False, "description": "http error"}
        except Exception as e:
            return {"ok": False, "description": str(e)}

    def get_me(self):
        return self.call("getMe")

    def get_chat(self, chat_id=None):
        return self.call("getChat", {"chat_id": chat_id or self.chat_id})

    def get_member(self, user_id, chat_id=None):
        return self.call(
            "getChatMember",
            {"chat_id": chat_id or self.chat_id, "user_id": user_id},
        )

    def create_topic(self, name, chat_id=None):
        return self.call(
            "createForumTopic", {"chat_id": chat_id or self.chat_id, "name": name}
        )

    def delete_topic(self, thread_id, chat_id=None):
        return self.call(
            "deleteForumTopic",
            {"chat_id": chat_id or self.chat_id, "message_thread_id": thread_id},
        )

    def delete_messages(self, ids, chat_id=None):
        return self.call(
            "deleteMessages",
            {"chat_id": chat_id or self.chat_id, "message_ids": json.dumps(ids)},
        )
