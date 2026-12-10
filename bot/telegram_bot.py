import requests
from config import TELEGRAM_BOT1_TOKEN, TELEGRAM_BOT2_TOKEN, TELEGRAM_CHAT_ID

class SecurityBot:
    def __init__(self):
        self.token1 = TELEGRAM_BOT1_TOKEN
        self.token2 = TELEGRAM_BOT2_TOKEN
        self.chat_id = TELEGRAM_CHAT_ID

    def send_message(self, text, bot_number=1):
        if bot_number not in (1, 2):
            raise ValueError("bot_number must be 1 or 2")

        token = self.token1 if bot_number == 1 else self.token2
        if not token:
            print(f"Bot {bot_number}: token is missing")
            return False

        url = f"https://api.telegram.org/bot{token}/sendMessage"
        payload = {
            "chat_id": self.chat_id,
            "text": text,
            "disable_web_page_preview": True,
        }
        try:
            response = requests.post(url, data=payload, timeout=15)
            response.raise_for_status()
            result = response.json()
        except requests.exceptions.RequestException as error:
            # Request exceptions may include the URL, which contains the bot token.
            print(f"Bot {bot_number}: request failed ({type(error).__name__})")
            return False
        except ValueError:
            print(f"Bot {bot_number}: Telegram returned invalid JSON")
            return False

        if not isinstance(result, dict) or result.get("ok") is not True:
            print(f"Bot {bot_number}: Telegram API rejected the message")
            return False
        return True
