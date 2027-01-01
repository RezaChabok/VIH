from datetime import date, timedelta
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import MagicMock, patch

from feed_quota import DailyQuota, ProviderBudget, SourceLimited

os.environ.update(
    {
        "DATABASE_URL": "sqlite://",
        "TELEGRAM_BOT1_TOKEN": "TEST_BOT1_TOKEN",
        "TELEGRAM_BOT2_TOKEN": "TEST_BOT2_TOKEN",
        "TELEGRAM_CHAT_ID": "TEST_CHAT_ID",
        "RAPIDAPI_KEY": "TEST_RAPIDAPI_KEY",
        "RAPIDAPI_KEY_MEDIUM": "TEST_MEDIUM_KEY",
    }
)

import main
from scrapers.medium_scraper import MediumScraper
from scrapers.twitter_scraper import TwitterScraper


class QuotaTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "quota.json"
        self.today = date(2027, 1, 27)
        self.shared = main.FeedRunBudget()
        self.quota = DailyQuota(self.path, self.today)

    def test_any_full_month_stays_within_plan(self):
        for name, cap in [("Medium", 150), ("Twitter", 1000)]:
            limits = []
            for offset in range(62):
                quota = DailyQuota(self.path, self.today + timedelta(days=offset))
                limits.append(ProviderBudget(self.shared, quota, name, cap).limit)
            for start in range(32):
                self.assertEqual(sum(limits[start:start + 31]), cap)

    def test_repeat_run_and_utc_rollover(self):
        source = ProviderBudget(self.shared, self.quota, "Medium", 150)
        for _ in range(source.limit):
            source.reserve_request()
        restored = DailyQuota(self.path, self.today)
        with self.assertRaises(SourceLimited):
            ProviderBudget(self.shared, restored, "Medium", 150).reserve_request()
        tomorrow = DailyQuota(self.path, self.today + timedelta(days=1))
        ProviderBudget(self.shared, tomorrow, "Medium", 150).reserve_request()

    def test_provider_429_isolated_and_persisted(self):
        twitter = TwitterScraper(ProviderBudget(self.shared, self.quota, "Twitter", 1000))
        medium = MagicMock()
        medium.fetch_and_process.return_value = True
        with patch("scrapers.twitter_scraper.requests.get", return_value=MagicMock(status_code=429)) as get:
            summary = main.run_feed(MagicMock(), twitter, medium, ["one", "two"],
                                    sleep_fn=lambda _: None, budget=self.shared, quota=self.quota)
        self.assertEqual(summary.status, "limited")
        self.assertEqual(get.call_count, 1)
        self.assertEqual(medium.fetch_and_process.call_count, 2)
        restored = DailyQuota(self.path, self.today)
        with self.assertRaises(SourceLimited):
            ProviderBudget(self.shared, restored, "Twitter", 1000).reserve_request()

    def test_medium_details_count_and_next_day_rotates(self):
        budget = ProviderBudget(self.shared, self.quota, "Medium", 150)
        medium = MediumScraper(budget)
        twitter = MagicMock()
        search = MagicMock(status_code=200)
        search.json.return_value = {"articles": ["1", "2", "3", "4", "5"]}
        detail = MagicMock(status_code=200)
        detail.json.return_value = {"title": "Example", "url": "https://example.org/item"}
        with (
            patch("scrapers.medium_scraper.requests.get", side_effect=[search] + [detail] * 5) as get,
            patch("scrapers.medium_scraper.get_session", return_value=MagicMock()),
            patch.object(medium, "_stored_link_by_canonical", {}),
            patch.object(budget, "sleep"),
        ):
            summary = main.run_feed(MagicMock(), twitter, medium, ["one", "two"],
                                    sleep_fn=lambda _: None, budget=self.shared, quota=self.quota)
        self.assertEqual(summary.status, "limited")
        self.assertEqual(get.call_count, budget.limit)
        self.assertEqual(twitter.process.call_count, 2)
        tomorrow = DailyQuota(self.path, self.today + timedelta(days=1))
        self.assertEqual(tomorrow.state["cursors"]["Medium"], 1)

    def test_both_exhausted_no_requests_or_false_completion(self):
        with (
            patch.dict(os.environ, FEED_STATE_PATH=str(self.path),
                       TWITTER_RESUME_ON="2099-01-01", MEDIUM_RESUME_ON="2099-01-01"),
            patch("requests.get") as get,
            patch.object(main, "SecurityBot") as bot,
            patch.object(main, "_write_feed_state") as write,
        ):
            self.assertEqual(main.main(), 0)
        self.assertEqual(write.call_args.args[1].status, "limited")
        get.assert_not_called()
        bot.return_value.send_message.assert_not_called()


class FeedRunTests(unittest.TestCase):
    def test_medium_article_fetch_fallback_is_hard_capped(self):
        with patch.dict(os.environ, VIH_ENABLE_ARTICLE_FETCH="1", VIH_ARTICLE_FETCH_MAX_PER_RUN="99"):
            scraper = MediumScraper()
            with patch("scrapers.medium_scraper.fetch_bounded_text", return_value="<p>body</p>") as fetch:
                self.assertEqual(scraper.max_article_fetches, 2)
                self.assertEqual(scraper._article_fetches, 0)
                from scrapers.medium_scraper import _optional_article_fetch
                self.assertEqual(_optional_article_fetch("https://medium.com/a", max_fetches=2, fetches_used=0), "body")
                self.assertEqual(_optional_article_fetch("https://medium.com/b", max_fetches=2, fetches_used=1), "body")
                self.assertEqual(_optional_article_fetch("https://medium.com/c", max_fetches=2, fetches_used=2), "")
                self.assertEqual(fetch.call_count, 2)

    def test_source_results_classify_complete_partial_and_failed(self):
        cases = (
            ([True, True], "complete"),
            ([True, False], "partial"),
            ([False, False], "failed"),
        )
        for outcomes, expected_status in cases:
            with self.subTest(expected_status=expected_status):
                bot = MagicMock()
                twitter = MagicMock()
                medium = MagicMock()
                twitter.process.return_value, medium.fetch_and_process.return_value = outcomes
                summary = main.run_feed(
                    bot,
                    twitter,
                    medium,
                    ["only-keyword"],
                    sleep_fn=lambda _seconds: None,
                )
                self.assertEqual(summary.status, expected_status)
                self.assertEqual(summary.total_keywords, 1)
                self.assertEqual(summary.requests_used, 0)

    def test_partial_feed_state_and_github_output_keep_status_and_cursor(self):
        summary = main.FeedRunSummary("partial", 17, 3, 5, ("Twitter:RequestException",), 3, "source_failures")
        with tempfile.TemporaryDirectory() as directory:
            state_path = Path(directory) / ".vih-feed-state.json"
            output_path = Path(directory) / "github-output.txt"
            main._write_feed_state(state_path, summary)
            with patch.dict(os.environ, {"GITHUB_OUTPUT": str(output_path)}):
                main._write_github_output(summary)

            state = json.loads(state_path.read_text(encoding="utf-8"))
            self.assertEqual(state["status"], "partial")
            self.assertEqual(state["next_keyword_index"], 3)
            self.assertEqual(
                output_path.read_text(encoding="utf-8"),
                "status=partial\nrequests_used=17\nkeywords_completed=3\nnext_keyword_index=3\n",
            )
            self.assertEqual(main._read_feed_state(state_path), 3)

    def test_run_audit_is_redacted_and_bounded(self):
        summary = main.FeedRunSummary(
            "partial", 2, 1, 3, ("Twitter:RequestException",), 1,
            "source_failures", "run-123", "2027-01-01T00:00:00+00:00",
            "2027-01-01T00:01:00+00:00",
        )
        with tempfile.TemporaryDirectory() as directory:
            state_path = Path(directory) / ".vih-feed-state.json"
            audit_path = Path(directory) / ".vih-run-audit.jsonl"
            with patch.dict(os.environ, {"VIH_RUN_AUDIT_PATH": str(audit_path)}):
                for _ in range(105):
                    main._write_run_audit(state_path, summary)
            rows = audit_path.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(rows), 100)
            self.assertNotIn("TOKEN", audit_path.read_text(encoding="utf-8"))
            self.assertEqual(json.loads(rows[-1])["run_id"], "run-123")

    def test_main_shares_one_budget_with_both_scrapers(self):
        budget = MagicMock()
        bot = MagicMock()
        twitter = MagicMock()
        medium = MagicMock()
        summary = main.FeedRunSummary("partial", 7, 1, 2, ("Twitter:RequestException",), 1, "source_failures")

        with (
            patch.object(main, "SecurityBot", return_value=bot),
            patch.object(main, "FeedRunBudget", return_value=budget) as make_budget,
            patch.object(main, "TwitterScraper", return_value=twitter) as make_twitter,
            patch.object(main, "MediumScraper", return_value=medium) as make_medium,
            patch.object(main, "run_feed", return_value=summary) as run_feed,
            patch.object(main, "_read_feed_state", return_value=0),
            patch.object(main, "_write_feed_state"),
            tempfile.TemporaryDirectory() as directory,
            patch.dict(os.environ, FEED_STATE_PATH=str(Path(directory) / "feed.json")),
            patch.object(main, "_write_github_output"),
            redirect_stdout(StringIO()),
        ):
            result = main.main()

        make_budget.assert_called_once_with()
        for make_scraper in (make_twitter, make_medium):
            self.assertIs(make_scraper.call_args.kwargs["request_budget"].shared, budget)
        self.assertIs(run_feed.call_args.kwargs["budget"], budget)
        self.assertEqual(result, 2)
        bot.send_message.assert_not_called()

    def test_deadline_stops_before_the_next_source_and_preserves_current_cursor(self):
        now = [0.0]
        budget = main.FeedRunBudget(
            max_requests=10,
            max_runtime_seconds=10,
            request_timeout_seconds=15,
            clock=lambda: now[0],
        )
        twitter = MagicMock()
        medium = MagicMock()
        def complete_after_deadline(_keyword, _bot):
            now[0] = 10.0
            return True

        twitter.process.side_effect = complete_after_deadline

        summary = main.run_feed(
            MagicMock(),
            twitter,
            medium,
            ["keyword-1", "keyword-2"],
            budget=budget,
            sleep_fn=lambda _seconds: None,
        )

        self.assertEqual(summary.status, "partial")
        self.assertEqual(summary.reason, "time_limit")
        self.assertEqual(summary.next_keyword_index, 0)
        self.assertEqual(medium.fetch_and_process.call_count, 0)
        self.assertEqual(summary.requests_used, 0)

    def test_budget_exhaustion_stops_before_later_sources_and_keywords(self):
        twitter = MagicMock()
        medium = MagicMock()
        twitter.process.side_effect = [True, main.FeedBudgetExceeded("request_limit")]
        medium.fetch_and_process.return_value = True

        summary = main.run_feed(
            MagicMock(),
            twitter,
            medium,
            ["keyword-1", "keyword-2"],
            sleep_fn=lambda _seconds: None,
        )

        self.assertEqual(summary.status, "partial")
        self.assertEqual(summary.reason, "request_limit")
        self.assertEqual(summary.next_keyword_index, 1)
        self.assertEqual(medium.fetch_and_process.call_count, 1)

    def test_medium_deadline_stops_before_delivering_another_article(self):
        now = [0.0]
        budget = main.FeedRunBudget(
            max_requests=10,
            max_runtime_seconds=10,
            request_timeout_seconds=15,
            clock=lambda: now[0],
        )
        scraper = MediumScraper(request_budget=budget)
        scraper._search_articles = MagicMock(return_value=["article-1"])

        def fetch_article_after_deadline(_article_id):
            now[0] = 10.0
            return {"title": "Synthetic advisory", "url": "https://medium.example.test/a"}

        scraper._get_article_info = MagicMock(side_effect=fetch_article_after_deadline)
        session = MagicMock()
        session.query.return_value.filter_by.return_value.first.return_value = None
        bot = MagicMock()
        with (
            patch("scrapers.medium_scraper.get_session", return_value=session),
            self.assertRaisesRegex(main.FeedBudgetExceeded, "time_limit"),
        ):
            scraper.fetch_and_process("query", bot)

        bot.send_message.assert_not_called()

    def test_twitter_deadline_stops_before_starting_another_message(self):
        now = [0.0]
        budget = main.FeedRunBudget(
            max_requests=10,
            max_runtime_seconds=10,
            request_timeout_seconds=15,
            clock=lambda: now[0],
        )
        scraper = TwitterScraper(request_budget=budget)
        scraper.fetch = MagicMock(
            return_value={
                "results": [
                    {"id": "tweet-1", "text": "first synthetic tweet"},
                    {"id": "tweet-2", "text": "second synthetic tweet"},
                ]
            }
        )
        session = MagicMock()
        session.query.return_value.filter_by.return_value.first.return_value = None
        bot = MagicMock()

        def deliver_and_expire_deadline(*_args, **_kwargs):
            now[0] = 10.0
            return True

        bot.send_message.side_effect = deliver_and_expire_deadline
        with (
            patch("scrapers.twitter_scraper.get_session", return_value=session),
            self.assertRaisesRegex(main.FeedBudgetExceeded, "time_limit"),
        ):
            scraper.process("query", bot)

        self.assertEqual(bot.send_message.call_count, 1)

    def test_twitter_unrecognized_success_response_shape_is_reported_as_failed(self):
        scraper = TwitterScraper()
        scraper.fetch = MagicMock(return_value={"unexpected": "payload"})
        with patch("scrapers.twitter_scraper.get_session") as get_session:
            get_session.return_value = MagicMock()
            result = scraper.process("query", MagicMock())
        self.assertIs(result, False)

    def test_twitter_explicit_empty_results_are_a_successful_search(self):
        scraper = TwitterScraper()
        scraper.fetch = MagicMock(return_value={"results": []})
        with patch("scrapers.twitter_scraper.get_session") as get_session:
            get_session.return_value = MagicMock()
            result = scraper.process("query", MagicMock())
        self.assertIs(result, True)

    def test_medium_empty_search_is_a_successful_source_operation(self):
        scraper = MediumScraper()
        scraper._search_articles = MagicMock(return_value=[])
        bot = MagicMock()
        with patch("scrapers.medium_scraper.get_session") as get_session:
            session = get_session.return_value
            result = scraper.fetch_and_process("query", bot)
        self.assertIs(result, True)
        session.close.assert_called_once_with()

    def test_medium_search_failure_is_reported_as_failed(self):
        scraper = MediumScraper()
        scraper._search_articles = MagicMock(return_value=None)
        bot = MagicMock()
        with patch("scrapers.medium_scraper.get_session") as get_session:
            get_session.return_value = MagicMock()
            result = scraper.fetch_and_process("query", bot)
        self.assertIs(result, False)

    def test_twitter_fetch_failure_is_reported_as_failed(self):
        scraper = TwitterScraper()
        scraper.fetch = MagicMock(return_value=None)
        with patch("scrapers.twitter_scraper.get_session") as get_session:
            get_session.return_value = MagicMock()
            result = scraper.process("query", MagicMock())
        self.assertIs(result, False)

    def test_medium_requests_use_the_run_budget_for_timeout_and_count(self):
        budget = MagicMock()
        budget.reserve_request.return_value = 3.0
        scraper = MediumScraper()
        scraper.request_budget = budget
        search_response = MagicMock()
        search_response.status_code = 200
        search_response.json.return_value = {"articles": ["article-1"]}
        article_response = MagicMock()
        article_response.status_code = 200
        article_response.json.return_value = {
            "title": "Synthetic security advisory",
            "url": "https://medium.example.test/advisory",
        }

        with patch(
            "scrapers.medium_scraper.requests.get",
            side_effect=[search_response, article_response],
        ) as get:
            scraper._search_articles("test query")
            scraper._get_article_info("article-1")

        self.assertEqual(budget.reserve_request.call_count, 2)
        self.assertEqual([call.kwargs["timeout"] for call in get.call_args_list], [3.0, 3.0])
        self.assertTrue(all(call.kwargs.get("allow_redirects") is False for call in get.call_args_list))

    def test_twitter_fetch_uses_the_run_budget_for_timeout_and_count(self):
        budget = MagicMock()
        budget.reserve_request.return_value = 4.0
        scraper = TwitterScraper()
        scraper.request_budget = budget
        response = MagicMock()
        response.status_code = 200
        response.json.return_value = {"results": []}

        with patch("scrapers.twitter_scraper.requests.get", return_value=response) as get:
            scraper.fetch("test query")

        budget.reserve_request.assert_called_once_with()
        self.assertEqual(get.call_args.kwargs["timeout"], 4.0)
        self.assertIs(get.call_args.kwargs.get("allow_redirects"), False)

    def test_request_budget_caps_calls_and_wall_time(self):
        budget_type = main.FeedRunBudget
        default_budget = budget_type()
        self.assertEqual(default_budget.max_requests, 200)
        self.assertEqual(default_budget.max_runtime_seconds, 900)
        self.assertEqual(default_budget.request_timeout_seconds, 15)
        for _ in range(200):
            default_budget.reserve_request()
        with self.assertRaisesRegex(main.FeedBudgetExceeded, "request_limit"):
            default_budget.reserve_request()

        now = [0.0]
        budget = budget_type(
            max_requests=2,
            max_runtime_seconds=10,
            request_timeout_seconds=15,
            clock=lambda: now[0],
        )
        self.assertEqual(budget.reserve_request(), 10)
        self.assertEqual(budget.reserve_request(), 10)
        with self.assertRaisesRegex(Exception, "request"):
            budget.reserve_request()
        self.assertEqual(budget.requests_used, 2)

        now[0] = 10.0
        with self.assertRaisesRegex(Exception, "time"):
            budget.check_time()

    def test_failed_sources_do_not_send_a_completed_message(self):
        bot = MagicMock()
        twitter = MagicMock()
        medium = MagicMock()
        twitter.process.side_effect = RuntimeError("synthetic Twitter failure")
        medium.fetch_and_process.side_effect = RuntimeError("synthetic Medium failure")
        output = StringIO()

        with (
            patch.object(main, "SecurityBot", return_value=bot),
            patch.object(main, "TwitterScraper", return_value=twitter),
            patch.object(main, "MediumScraper", return_value=medium),
            patch.object(main, "_read_feed_state", return_value=0),
            patch.object(main, "_write_feed_state"),
            tempfile.TemporaryDirectory() as directory,
            patch.dict(os.environ, FEED_STATE_PATH=str(Path(directory) / "feed.json")),
            patch.object(main, "_write_github_output"),
            patch.object(main.time, "sleep"),
            redirect_stdout(output),
            redirect_stderr(output),
        ):
            main.main()

        sent_texts = [str(call.args[0]) for call in bot.send_message.call_args_list]
        self.assertFalse(any("completed" in text.lower() for text in sent_texts))


if __name__ == "__main__":
    unittest.main()
