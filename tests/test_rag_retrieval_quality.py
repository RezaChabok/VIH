import tempfile
import unittest
from pathlib import Path

from vih_rag.store import LocalRAGStore

SYNTHETIC_ARTICLES = (
    {
        "article_id": "eval-auth-en",
        "title": "Authentication bypass advisory",
        "source": "Synthetic English corpus",
        "url": "https://eval.example.test/auth-en",
        "published_at": "2026-01-01",
        "text": "CVE-2026-12345 describes an authentication bypass in the gateway login flow.",
    },
    {
        "article_id": "eval-auth-fa",
        "title": "هشدار دور زدن احراز هویت",
        "source": "مجموعهٔ آزمایشی فارسی",
        "url": "https://eval.example.test/auth-fa",
        "published_at": "2026-01-02",
        "text": "این آسیب‌پذیری دور زدن احراز هویت در درگاه ورود را توضیح می‌دهد.",
    },
    {
        "article_id": "eval-sqli-en",
        "title": "SQL injection in search endpoint",
        "source": "Synthetic English corpus",
        "url": "https://eval.example.test/sqli-en",
        "published_at": "2026-01-03",
        "text": "SQL injection exposes database records through the search endpoint.",
    },
    {
        "article_id": "eval-sqli-fa",
        "title": "تزریق SQL در جست‌وجو",
        "source": "مجموعهٔ آزمایشی فارسی",
        "url": "https://eval.example.test/sqli-fa",
        "published_at": "2026-01-04",
        "text": "تزریق SQL در پایگاه داده از مسیر جست‌وجوی سامانه رخ می‌دهد.",
    },
    {
        "article_id": "eval-ssrf-en",
        "title": "SSRF and internal service access",
        "source": "Synthetic English corpus",
        "url": "https://eval.example.test/ssrf-en",
        "published_at": "2026-01-05",
        "text": "Server-side request forgery reaches internal services from a public endpoint.",
    },
    {
        "article_id": "eval-ssrf-fa",
        "title": "جعل درخواست سمت سرور و سرویس داخلی",
        "source": "مجموعهٔ آزمایشی فارسی",
        "url": "https://eval.example.test/ssrf-fa",
        "published_at": "2026-01-06",
        "text": "جعل درخواست سمت سرور امکان دسترسی به سرویس داخلی را فراهم می‌کند.",
    },
)


class SyntheticRetrievalQualityTests(unittest.TestCase):
    def test_persian_and_english_lexical_queries_hit_expected_articles_at_three(self):
        query_set = (
            ("authentication bypass", "eval-auth-en"),
            ("دور زدن احراز هویت", "eval-auth-fa"),
            ("دور زدن احراز هويت", "eval-auth-fa"),
            ("SQL injection database", "eval-sqli-en"),
            ("تزریق SQL پایگاه داده", "eval-sqli-fa"),
            ("server-side request forgery internal", "eval-ssrf-en"),
            ("جعل درخواست سمت سرور سرویس داخلی", "eval-ssrf-fa"),
        )
        with (
            tempfile.TemporaryDirectory() as directory,
            LocalRAGStore(Path(directory) / "eval.sqlite3", profile="compact") as store,
        ):
            for article in SYNTHETIC_ARTICLES:
                store.ingest_article(article)
            hits = sum(
                expected_id in {result["article_id"] for result in store.search(query, limit=3)}
                for query, expected_id in query_set
            )

        self.assertEqual(hits, len(query_set))


if __name__ == "__main__":
    unittest.main()
