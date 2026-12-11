import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from vih_rag import export_feed


class RAGFeedExportTests(unittest.TestCase):
    def test_export_removes_unprintable_source_controls(self):
        tweets = [("123", "CVE-2026-1234\x01 detected\nPatch\x7f available")]
        posts = [
            (
                "https://medium.com/@research/example-story-123",
                "Control\x01 plane advisory",
                "The\x00 endpoint leaks tokens.",
            )
        ]

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            before = root / "before.json"
            output = root / "dist" / "feed.json"
            before.write_text(
                json.dumps({"tweet_ids": [], "post_urls": []}), encoding="utf-8"
            )

            with (
                patch.object(export_feed, "_read_feed_rows", return_value=(tweets, posts)),
                patch.dict(os.environ, {"GITHUB_OUTPUT": ""}),
            ):
                result = export_feed.export(str(before), str(output))

            self.assertEqual(result, 0)
            articles = json.loads(output.read_text(encoding="utf-8"))

        by_id = {article["article_id"]: article for article in articles}
        self.assertEqual(by_id["x:123"]["text"], "CVE-2026-1234 detected\nPatch available")
        medium = next(article for article in articles if article["source"] == "Medium")
        self.assertEqual(medium["title"], "Control plane advisory")
        self.assertEqual(medium["text"], "The endpoint leaks tokens.")

    def test_bounded_text_preserves_persian_joiners(self):
        self.assertEqual(
            export_feed._bounded_article_text("آسیب\u200cپذیری مهم"),
            "آسیب\u200cپذیری مهم",
        )


if __name__ == "__main__":
    unittest.main()
