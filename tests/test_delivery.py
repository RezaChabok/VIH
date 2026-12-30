import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from database import Base, Delivery, Tweet
from delivery import drain, enqueue


class DeliveryTests(unittest.TestCase):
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
