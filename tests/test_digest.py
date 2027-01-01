import unittest

from bot.digest import build_digest, split_digest
from bot.telegram_bot import telegram_text_units


class DigestTests(unittest.TestCase):
    def test_digest_deduplicates_and_preserves_source_link(self):
        messages = [
            "Alert one\nhttps://example.org/one",
            "Alert one\nhttps://example.org/one",
            "Alert two\nhttps://example.org/two",
        ]
        digest = build_digest(messages, max_units=200)
        self.assertIn("https://example.org/one", digest)
        self.assertNotIn("Alert one\nhttps://example.org/one\n\nAlert one", digest)

    def test_split_digest_is_bounded(self):
        messages = [f"Alert {i}\nhttps://example.org/{i}" for i in range(8)]
        chunks = split_digest(messages, max_units=128)
        self.assertGreater(len(chunks), 1)
        self.assertTrue(all(telegram_text_units(chunk) <= 128 for chunk in chunks))
