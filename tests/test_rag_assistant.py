import tempfile
import unittest
from pathlib import Path

from vih_rag.assistant import answer_from_retrieval
from vih_rag.store import LocalRAGStore


class RetrievalAssistantTests(unittest.TestCase):
    def test_unanswerable_query_returns_explicit_no_evidence(self):
        with tempfile.TemporaryDirectory() as directory:
            with LocalRAGStore(Path(directory) / "rag.db") as store:
                store.ingest_article({
                    "article_id": "a1", "title": "Synthetic", "source": "fixture",
                    "url": "https://example.org/a1", "published_at": "2027-01-01",
                    "text": "This document discusses authentication bypass.",
                })
                result = answer_from_retrieval(store, "unrelated Bluetooth firmware")
        self.assertEqual(result["mode"], "retrieval_only")
        self.assertEqual(result["evidence"], [])
        self.assertIn("شواهد کافی", result["answer"])

    def test_answer_contains_only_cited_retrieval_evidence(self):
        with tempfile.TemporaryDirectory() as directory:
            with LocalRAGStore(Path(directory) / "rag.db") as store:
                store.ingest_article({
                    "article_id": "a1", "title": "Synthetic", "source": "fixture",
                    "url": "https://example.org/a1", "published_at": "2027-01-01",
                    "text": "Authentication bypass affects the fictional gateway.",
                })
                result = answer_from_retrieval(store, "authentication bypass", language="en")
        self.assertEqual(result["answer"], "Relevant results from stored evidence:")
        self.assertEqual(result["evidence"][0]["citation"], "[a1#chunk-1]")
        self.assertEqual(result["evidence"][0]["url"], "https://example.org/a1")
