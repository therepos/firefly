"""Telegram summaries. Optional: without a bot token and chat id, messages go to the log only."""
import json
import urllib.error
import urllib.request


class Telegram:
    def __init__(self, token, chat_id, timeout=30):
        self.url = f"https://api.telegram.org/bot{token}/sendMessage"
        self.chat_id, self.timeout = chat_id, timeout

    @classmethod
    def from_env(cls, env):
        token, chat = env.get("TELEGRAM_BOT_TOKEN", "").strip(), env.get("TELEGRAM_CHAT_ID", "").strip()
        return cls(token, chat) if token and chat else None

    def send(self, text):
        body = json.dumps({"chat_id": self.chat_id, "text": text[:4000],
                           "disable_web_page_preview": True}).encode()
        req = urllib.request.Request(self.url, data=body, method="POST",
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                return json.loads(r.read()).get("ok", False)
        except (urllib.error.URLError, TimeoutError, OSError, ValueError):
            return False
