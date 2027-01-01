import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from database import Base, Delivery, Tweet
from bot.telegram_bot import fit_telegram_message, telegram_text_units
from delivery import UncertainDelivery, drain, enqueue


class DeliveryTests(unittest.TestCase):
    def test_telegram_length_preserves_the_source_link(self):
        link = "https://example.test/news"
        text = fit_telegram_message("🌱" * 5000 + "\n" + link)
        self.assertLessEqual(telegram_text_units(text), 4096)
        self.assertTrue(text.endswith("\n" + link))

    def test_telegram_receipts_prevent_resending_and_ambiguity_blocks_retry(self):
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        sessions = sessionmaker(engine)
        with sessions.begin() as session:
            for text in ("confirmed", "unchecked", "waiting"):
                enqueue(session, None, text, 1)

        attempted = []

        def deliver(row_id, payload):
            attempted.append(row_id)
            if payload["message"] == "unchecked":
                raise UncertainDelivery
            return 1234

        with patch("delivery.get_session", sessions):
            self.assertEqual(drain("telegram", deliver, track_receipts=True), 1)
            self.assertEqual(drain("telegram", deliver, track_receipts=True), 1)
            self.assertEqual(drain("telegram", deliver, track_receipts=True), 0)
        self.assertEqual(attempted, [1, 2, 3])
        with sessions() as session:
            self.assertEqual(session.get(Delivery, 1).payload["telegram_message_id"], 1234)
            self.assertEqual(session.get(Delivery, 2).last_error, "telegram_unconfirmed")
        with patch("delivery.get_session", sessions):
            with self.assertRaises(SystemExit):
                drain("telegram", deliver, track_receipts=True, held_retry=(2, "wrong"))
            digest = hashlib.sha256(b"unchecked").hexdigest()
            self.assertEqual(drain("telegram", lambda *_: 1235, track_receipts=True,
                                   held_retry=(2, digest)), 1)
            with self.assertRaises(SystemExit):
                drain("telegram", deliver, track_receipts=True, held_retry=(2, digest))
        self.assertEqual(attempted, [1, 2, 3])

    def test_destinations_survive_restarts_independently(self):
        with tempfile.TemporaryDirectory() as directory:
            url = f"sqlite:///{Path(directory) / 'queue.db'}"
            engine = create_engine(url)
            Base.metadata.create_all(engine)
            sessions = sessionmaker(engine)
            with sessions.begin() as session:
                session.add(Tweet(id=1, text="fixture"))
                enqueue(session, {"article_id": "x:1"}, "fixture", 1)
            engine.dispose()

            engine = create_engine(url)
            sessions = sessionmaker(engine)
            with patch("delivery.get_session", sessions):
                def unavailable(*_args):
                    raise ValueError("unavailable")

                self.assertEqual(drain("telegram", unavailable), 0)
                self.assertEqual(drain("taprepo", lambda *_args: None), 1)
                self.assertEqual(drain("taprepo", lambda *_args: self.fail("already acknowledged")), 0)
            with sessions() as session:
                item = session.query(Delivery).filter_by(destination="telegram").one()
                self.assertEqual(item.attempts, 1)
                self.assertIsNotNone(item.retry_at)
                self.assertIsNone(item.delivered_at)
            engine.dispose()
