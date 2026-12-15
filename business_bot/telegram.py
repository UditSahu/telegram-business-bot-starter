from contextlib import closing
from dataclasses import dataclass
from http.client import HTTPException
import json
import ssl
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


@dataclass(frozen=True)
class TelegramError(Exception):
    kind: str
    retry_after: int = 0


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class Telegram:
    def __init__(self, token, staff_chat_id, poll_seconds):
        self._token = token
        self._staff = staff_chat_id
        self.poll_seconds = poll_seconds
        # Only the fixed HTTPS API target may receive a token. Do not use inherited proxies.
        self._opener = build_opener(ProxyHandler({}), NoRedirect())

    def _request(self, method, payload, timeout=8):
        request = Request(f"https://api.telegram.org/bot{self._token}/{method}",
                          data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"})
        status = 0
        try:
            with self._opener.open(request, timeout=timeout) as response:
                status, data = response.status, response.read(1_048_577)
        except HTTPError as exc:
            status = exc.code
            try:
                with closing(exc):
                    data = exc.read(1_048_577)
            except (OSError, ValueError, HTTPException):
                data = b""
        except (TimeoutError, URLError, ConnectionError, ssl.SSLError, OSError, HTTPException):
            raise TelegramError("uncertain") from None
        if status == 429:
            payload = self._decode(data)
            params = payload.get("parameters") if payload else None
            delay = params.get("retry_after", 30) if isinstance(params, dict) else 30
            # Refuse to retry automatically when the provider requests a very long wait.
            if type(delay) is int and delay > 86_400:
                raise TelegramError("blocked")
            raise TelegramError("throttled", max(1, delay) if type(delay) is int else 30)
        if status == 409:
            raise TelegramError("conflict")
        if 300 <= status < 500:
            raise TelegramError("blocked")
        body = self._decode(data)
        if 200 <= status < 300 and body and body.get("ok") is True and "result" in body:
            return body["result"]
        raise TelegramError("uncertain")

    @staticmethod
    def _decode(data):
        if len(data) > 1_048_576:
            return None
        try:
            body = json.loads(data)
        except (ValueError, UnicodeError, RecursionError):
            return None
        return body if isinstance(body, dict) else None

    def verify(self):
        bot = self._request("getMe", {})
        chat = self._request("getChat", {"chat_id": self._staff})
        if (not isinstance(bot, dict) or bot.get("is_bot") is not True
                or type(bot.get("id")) is not int or not 0 < bot["id"] < 2**52):
            raise TelegramError("blocked")
        if (not isinstance(chat, dict) or chat.get("id") != self._staff or chat.get("username")
                or chat.get("active_usernames") or chat.get("type") not in ("group", "supergroup")):
            raise TelegramError("blocked")
        return bot["id"]

    def updates(self, offset, wait):
        payload = {"timeout": wait, "limit": 20, "allowed_updates": ["message", "callback_query"]}
        if offset is not None:
            payload["offset"] = offset
        result = self._request("getUpdates", payload, timeout=wait + 5)
        if not isinstance(result, list) or any(
            not isinstance(row, dict) or type(row.get("update_id")) is not int
            or not 0 <= row["update_id"] < 2**52 for row in result
        ):
            raise TelegramError("uncertain")
        return sorted(result, key=lambda row: row["update_id"])

    def answer(self, event, text=""):
        self._request("answerCallbackQuery", {"callback_query_id": event.callback_id, "text": text})

    def reply(self, event, outcome):
        payload = {"chat_id": event.chat_id, "text": outcome.text}
        if outcome.buttons:
            payload["reply_markup"] = {
                "inline_keyboard": [[{"text": text, "callback_data": action}] for text, action in outcome.buttons]
            }
        self._request("sendMessage", payload)

    def notify(self, item):
        text = f"New enquiry {item['reference']}\nService: {item['service']}\nNext step: {item['route']}"
        self._request("sendMessage", {"chat_id": self._staff, "text": text, "protect_content": True})
