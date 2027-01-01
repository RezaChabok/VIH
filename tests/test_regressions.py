import os
import subprocess
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import MagicMock, patch

os.environ.update({
    "DATABASE_URL": "sqlite://",
    "TELEGRAM_BOT1_TOKEN": "TEST_BOT1_TOKEN",
    "TELEGRAM_BOT2_TOKEN": "TEST_BOT2_TOKEN",
    "TELEGRAM_CHAT_ID": "TEST_CHAT_ID",
    "RAPIDAPI_KEY": "TEST_RAPIDAPI_KEY",
    "RAPIDAPI_KEY_MEDIUM": "TEST_MEDIUM_KEY",
})

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
import requests

import database
from database import Base, Delivery, Post, Tweet
from bot.telegram_bot import SecurityBot
import scrapers.medium_scraper as medium_module
import scrapers.twitter_scraper as twitter_module


REPO_ROOT = Path(__file__).resolve().parents[1]


class RegressionTests(unittest.TestCase):
    def test_pythonanywhere_script_exposes_read_only_status_command(self):
        script = (REPO_ROOT / "scripts" / "pythonanywhere_feed.sh").read_text(encoding="utf-8")
        self.assertIn('"${1:-}" == "--status"', script)
        self.assertIn("last_run_status", script)
        self.assertIn("delivered_at IS NULL", script)

    @classmethod
    def setUpClass(cls):
        cls.engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(cls.engine)
        cls.Session = sessionmaker(bind=cls.engine)

    @classmethod
    def tearDownClass(cls):
        cls.engine.dispose()

    def setUp(self):
        Base.metadata.drop_all(self.engine)
        Base.metadata.create_all(self.engine)

    @patch("bot.telegram_bot.TELEGRAM_BOT1_TOKEN", "TEST_BOT1_TOKEN")
    def test_sender_returns_false_and_does_not_log_token_on_http_error(self):
        bot = SecurityBot()
        output = StringIO()
        with patch(
            "bot.telegram_bot.requests.post",
            side_effect=requests.HTTPError(
                "400 Client Error for url: "
                "https://api.telegram.org/botTEST_BOT1_TOKEN/sendMessage"
            ),
        ) as post, redirect_stdout(output):
            sent = bot.send_message("hello")

        post.assert_called_once()
        self.assertIs(sent, False)
        self.assertNotIn("TEST_BOT1_TOKEN", output.getvalue())

    @patch("bot.telegram_bot.TELEGRAM_BOT1_TOKEN", "TEST_BOT1_TOKEN")
    def test_sender_returns_true_only_for_telegram_ok_response(self):
        bot = SecurityBot()
        response = MagicMock()
        response.json.return_value = {"ok": True, "result": {}}
        with patch("bot.telegram_bot.requests.post", return_value=response):
            self.assertIs(bot.send_message("hello"), True)

        response.json.return_value = {"ok": False, "description": "rejected"}
        with patch("bot.telegram_bot.requests.post", return_value=response):
            self.assertIs(bot.send_message("hello"), False)

    def test_twitter_item_is_not_marked_seen_when_send_fails(self):
        scraper = twitter_module.TwitterScraper()
        scraper.fetch = lambda keyword: {
            "results": [{"id": "123456", "text": "security update"}]
        }
        bot = MagicMock()
        bot.send_message.return_value = False

        with patch.object(twitter_module, "get_session", self.Session):
            scraper.process("test", bot)

        with self.Session() as session:
            self.assertIsNone(session.query(Tweet).filter_by(id=123456).first())

    def test_medium_item_is_not_marked_seen_when_send_fails(self):
        scraper = medium_module.MediumScraper()
        scraper._search_articles = lambda keyword: ["article-1"]
        scraper._get_article_info = lambda article_id: {
            "title": "Security article",
            "url": "https://medium.example/article-1",
        }
        bot = MagicMock()
        bot.send_message.return_value = False

        with patch.object(medium_module, "get_session", self.Session), patch.object(
            medium_module.time, "sleep"
        ):
            scraper.fetch_and_process("test", bot)

        with self.Session() as session:
            self.assertIsNone(
                session.query(Post)
                .filter_by(link="https://medium.example/article-1")
                .first()
            )

    def test_sqlite_feed_stores_records_and_queues_only_telegram(self):
        twitter = twitter_module.TwitterScraper()
        twitter.fetch = lambda _keyword: {"results": [{"id": "123456", "text": "news"}]}
        medium = medium_module.MediumScraper()
        medium._search_articles = lambda _keyword: ["article-1"]
        medium._get_article_info = lambda _article_id: {
            "title": "Security article", "url": "https://medium.example/article-1",
        }
        bot = MagicMock()
        bot.send_message.side_effect = AssertionError("collection must not contact Telegram")
        with patch.dict(os.environ, {"VIH_TELEGRAM_OUTBOX": "1", "VIH_DELIVERY_OUTBOX": "0"}), \
                patch.object(twitter_module, "get_session", self.Session), \
                patch.object(medium_module, "get_session", self.Session), \
                patch.object(medium_module.time, "sleep"):
            for _ in range(2):
                self.assertTrue(twitter.process("fixture", bot))
                self.assertTrue(medium.fetch_and_process("fixture", bot))

        bot.send_message.assert_not_called()
        with self.Session() as session:
            self.assertEqual(session.query(Tweet).count(), 1)
            self.assertEqual(session.query(Post).count(), 1)
            deliveries = session.query(Delivery).order_by(Delivery.id).all()
            self.assertEqual(
                [(row.destination, row.payload["bot_number"]) for row in deliveries],
                [("telegram", 1), ("telegram", 2)],
            )

    def test_database_builds_postgres_url_with_special_password_characters(self):
        engine_factory = getattr(database, "create_database_engine", None)
        self.assertTrue(callable(engine_factory), "database engine factory is missing")
        with patch.dict(
            os.environ,
            {
                "DATABASE_URL": "",
                "DATABASE_HOST": "db",
                "DATABASE_PORT": "5432",
                "DATABASE_NAME": "vih_db",
                "DATABASE_USER": "vih_user",
                "DATABASE_PASSWORD": "p@ss:/word",
            },
        ):
            engine = engine_factory()
        try:
            self.assertEqual(engine.url.password, "p@ss:/word")
            self.assertEqual(engine.url.host, "db")
        finally:
            engine.dispose()

    def test_workflow_restores_before_run_and_saves_after_run_with_fresh_keys(self):
        workflow = (REPO_ROOT / ".github/workflows/daily_security_feed.yml").read_text()
        self.assertIn("uses: actions/cache/restore@0057852bfaa89a56745cba8c7296529d2fc39830", workflow)
        self.assertIn("uses: actions/cache/save@0057852bfaa89a56745cba8c7296529d2fc39830", workflow)
        self.assertIn("${{ github.run_id }}", workflow)
        restore = workflow.split("id: cache-db", 1)[1].split("- name: Set up Python", 1)[0]
        versioned, legacy = restore.split("id: legacy-db")
        self.assertIn("restore-keys: vih-db-${{ runner.os }}-", versioned)
        self.assertNotIn("vih-database", versioned)
        self.assertIn("!steps.cache-db.outputs.cache-matched-key", legacy)
        self.assertIn("key: vih-database", legacy)
        self.assertIn("PRAGMA quick_check", legacy)
        self.assertIn("Run regression tests", workflow)
        self.assertNotIn("uses: actions/cache@v4", workflow)

    def test_gitignore_ignores_env_variants_but_allows_example(self):
        ignored = subprocess.run(
            ["git", "check-ignore", "--no-index", "--stdin"],
            cwd=REPO_ROOT,
            input=".env.production\n.env.local\n.env.example\n.vih-feed-state.json\n",
            capture_output=True,
            text=True,
            check=False,
        )

        self.assertIn(".env.production", ignored.stdout.splitlines())
        self.assertIn(".env.local", ignored.stdout.splitlines())
        self.assertIn(".vih-feed-state.json", ignored.stdout.splitlines())
        self.assertNotIn(".env.example", ignored.stdout.splitlines())

    def test_docker_setup_supplies_required_medium_key_and_has_dockerfile(self):
        compose = (REPO_ROOT / "docker-compose.yml").read_text()
        env_example = (REPO_ROOT / ".env.example").read_text()
        self.assertTrue((REPO_ROOT / "Dockerfile").is_file())
        self.assertIn("RAPIDAPI_KEY_MEDIUM:", compose)
        self.assertIn("RAPIDAPI_KEY_MEDIUM=", env_example)
        self.assertIn("DATABASE_PASSWORD:", compose)


if __name__ == "__main__":
    unittest.main()
