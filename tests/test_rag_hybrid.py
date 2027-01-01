import tempfile
import unittest
from pathlib import Path

from vih_rag.hybrid import hybrid_search, reciprocal_rank_fusion
from vih_rag.store import LocalRAGStore


class HybridRetrievalTests(unittest.TestCase):
    def test_rrf_fuses_and_deduplicates_rankings(self):
        result = reciprocal_rank_fusion(
            [{"article_id": "a"}, {"article_id": "b"}],
            [{"article_id": "b"}, {"article_id": "c"}],
            limit=3,
        )
        self.assertEqual([row["article_id"] for row in result], ["b", "a", "c"])

    def test_missing_semantic_index_keeps_fts_fallback(self):
        with tempfile.TemporaryDirectory() as directory:
            with LocalRAGStore(Path(directory) / "rag.db") as store:
                store.ingest_article({
                    "article_id": "a1", "title": "Gateway", "source": "fixture",
                    "url": "https://example.org/a1", "published_at": "2027-01-01",
                    "text": "Authentication bypass in the gateway.",
                })
                result = hybrid_search(store, "authentication bypass")
        self.assertEqual(result["mode"], "fts5_fallback")
        self.assertEqual(result["results"][0]["article_id"], "a1")
