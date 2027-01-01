from pathlib import Path

import requests
from config import TELEGRAM_BOT1_TOKEN, TELEGRAM_BOT2_TOKEN, TELEGRAM_CHAT_ID

MAX_TELEGRAM_TEXT_UNITS = 4096


def telegram_text_units(text):
    return len(text.encode("utf-16-le")) // 2


def fit_telegram_message(text):
    """Keep a single Telegram message and preserve the source link when present."""
    if telegram_text_units(text) <= MAX_TELEGRAM_TEXT_UNITS:
        return text
    body, separator, tail = text.rpartition("\n")
    footer = separator + tail if tail.startswith(("https://", "http://")) else ""
    marker = "\n[…]"
    if telegram_text_units(footer + marker) >= MAX_TELEGRAM_TEXT_UNITS:
        footer = ""
    available = MAX_TELEGRAM_TEXT_UNITS - telegram_text_units(marker + footer)
    prefix = (body if footer else text).encode("utf-16-le")[:available * 2]
    return prefix.decode("utf-16-le", errors="ignore").rstrip() + marker + footer


class TelegramDeliveryError(ValueError):
    def __init__(self, status=None, *, reason="request failed", retry_after=None, uncertain=False):
        super().__init__(f"HTTP {status}: {reason}" if status else reason)
        self.status = status
        self.retry_after = retry_after
        self.uncertain = uncertain


class SecurityBot:
    def __init__(self):
        self.token1 = TELEGRAM_BOT1_TOKEN
        self.token2 = TELEGRAM_BOT2_TOKEN
        self.chat_id = TELEGRAM_CHAT_ID

    def send_message(self, text, bot_number=1):
        try:
            self._send_message(text, bot_number)
        except TelegramDeliveryError as exc:
            print(f"Bot {bot_number}: {exc}")
            return False
        return True

    def send_message_with_receipt(self, text, bot_number=1):
        result = self._send_message(text, bot_number).get("result")
        message_id = result.get("message_id") if isinstance(result, dict) else None
        if type(message_id) is not int or message_id <= 0:
            raise TelegramDeliveryError(reason="missing message receipt", uncertain=True)
        chat = result.get("chat")
        return message_id, chat.get("type") if isinstance(chat, dict) else None

    def _send_message(self, text, bot_number):
        if bot_number not in (1, 2):
            raise ValueError("bot_number must be 1 or 2")

        token = self.token1 if bot_number == 1 else self.token2
        if not token:
            raise TelegramDeliveryError(reason="missing bot token")

        url = f"https://api.telegram.org/bot{token}/sendMessage"
        payload = {
            "chat_id": self.chat_id,
            "text": fit_telegram_message(text),
            "disable_web_page_preview": True,
        }
        try:
            response = requests.post(url, data=payload, timeout=15, allow_redirects=False)
            response.raise_for_status()
        except requests.exceptions.HTTPError as exc:
            status = getattr(exc.response, "status_code", None)
            try:
                body = exc.response.json() if exc.response is not None else {}
            except ValueError:
                body = {}
            if not isinstance(body, dict):
                body = {}
            description = str(body.get("description", "")).casefold()
            reason = next((item for item in ("message is too long", "chat not found", "message text is empty")
                           if item in description), "request rejected")
            parameters = body.get("parameters")
            retry_after = parameters.get("retry_after") if isinstance(parameters, dict) else None
            raise TelegramDeliveryError(status, reason=reason, retry_after=retry_after,
                                        uncertain=status is None or status >= 500) from None
        except requests.exceptions.RequestException:
            # A lost response can hide a successful send. Never log the token-bearing URL.
            raise TelegramDeliveryError(reason="delivery response unavailable", uncertain=True) from None
        try:
            result = response.json()
        except ValueError:
            raise TelegramDeliveryError(reason="invalid delivery response", uncertain=True) from None

        if not isinstance(result, dict) or result.get("ok") is not True:
            raise TelegramDeliveryError(reason="Telegram did not confirm delivery", uncertain=True)
        return result

    def send_document(self, path, bot_number=1):
        if bot_number not in (1, 2):
            raise ValueError("bot_number must be 1 or 2")

        token = self.token1 if bot_number == 1 else self.token2
        if not token:
            print(f"Bot {bot_number}: token is missing")
            return False

        document_path = Path(path)
        if not document_path.is_file():
            print(f"Bot {bot_number}: document file is unavailable")
            return False

        url = f"https://api.telegram.org/bot{token}/sendDocument"
        try:
            with document_path.open("rb") as document:
                response = requests.post(
                    url,
                    data={"chat_id": self.chat_id},
                    files={"document": (document_path.name, document, "application/json")},
                    timeout=30,
                )
                response.raise_for_status()
                result = response.json()
        except requests.exceptions.RequestException as error:
            # Request exceptions may include the URL, which contains the bot token.
            print(f"Bot {bot_number}: document delivery failed ({type(error).__name__})")
            return False
        except ValueError:
            print(f"Bot {bot_number}: Telegram returned invalid JSON")
            return False

        if not isinstance(result, dict) or result.get("ok") is not True:
            print(f"Bot {bot_number}: Telegram API rejected the document")
            return False
        return True
