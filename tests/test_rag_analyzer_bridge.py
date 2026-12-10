import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from vih_ai.analyzer import AnalysisValidationError
from vih_rag.analyzer_bridge import analyze_search_results
from vih_rag.store import LocalRAGStore


class RAGAnalyzerBridgeTests(unittest.TestCase):
    @staticmethod
    def _model_result(evidence=None, cves=None):
        return {
            "language": "en",
            "summary_fa": "این هشدار دربارهٔ دور زدن احراز هویت است.",
            "topic_tags": ["authentication"],
            "cve_ids": ["CVE-2026-12345"] if cves is None else cves,
            "products": ["Example Gateway"],
            "evidence": ["e1"] if evidence is None else evidence,
            "confidence": "medium",
            "limitations": [],
        }

    def test_local_retrieval_excerpt_reaches_mock_analyzer_and_maps_to_citation(self):
        article_text = "CVE-2026-12345 describes an authentication bypass in Example Gateway."
        article = {
            "article_id": "bridge-article-1",
            "title": "Gateway authentication advisory",
            "source": "Synthetic Research",
            "url": "https://research.example.test/gateway",
            "published_at": "2026-12-08",
            "text": article_text,
        }
        provider = Mock()
        provider.generate_json.return_value = self._model_result()

        with (
            tempfile.TemporaryDirectory() as directory,
            LocalRAGStore(Path(directory) / "rag.sqlite3", profile="compact") as store,
        ):
            store.ingest_article(article)
            result = analyze_search_results(
                store,
                "authentication bypass",
                provider,
                "mock-model",
                limit=3,
            )

        self.assertEqual(result["mode"], "local_fts5_then_injected_analyzer")
        self.assertEqual(result["result_count"], 1)
        hit = result["results"][0]
        self.assertEqual(hit["citation"], "[bridge-article-1#chunk-1]")
        self.assertEqual(hit["analysis"]["evidence"], [hit["citation"]])
        provider.generate_json.assert_called_once()
        model_id, prompt = provider.generate_json.call_args.args
        self.assertEqual(model_id, "mock-model")
        self.assertIn(article_text, prompt)
        self.assertIn(article["title"], prompt)
        self.assertIn("untrusted", prompt.lower())
        self.assertNotIn(article["article_id"], prompt)
        self.assertNotIn(article["url"], prompt)

    def test_invalid_analyzer_evidence_is_rejected_before_citation_mapping(self):
        article = {
            "article_id": "bridge-article-2",
            "title": "Authentication advisory",
            "source": "Synthetic Research",
            "url": "https://research.example.test/auth",
            "published_at": "",
            "text": "CVE-2026-12345 documents an authentication bypass on a protected route.",
        }
        provider = Mock()
        provider.generate_json.return_value = self._model_result(["invented-id"])

        with (
            tempfile.TemporaryDirectory() as directory,
            LocalRAGStore(Path(directory) / "rag.sqlite3", profile="compact") as store,
        ):
            store.ingest_article(article)
            with self.assertRaises(AnalysisValidationError):
                analyze_search_results(store, "authentication bypass", provider, "mock-model")

    def test_no_retrieval_hits_do_not_call_the_analyzer(self):
        provider = Mock()
        with (
            tempfile.TemporaryDirectory() as directory,
            LocalRAGStore(Path(directory) / "rag.sqlite3", profile="compact") as store,
        ):
            result = analyze_search_results(store, "missingterm", provider, "mock-model")
        self.assertEqual(result["results"], [])
        self.assertEqual(result["result_count"], 0)
        provider.generate_json.assert_not_called()

    def test_split_excerpt_segments_map_back_to_the_same_chunk_citation(self):
        citation = "[long-article#chunk-1]"
        fake_hit = {
            "article_id": "long-article",
            "chunk_id": "long-article#chunk-1",
            "citation": citation,
            "title": "Long excerpt",
            "source": "Synthetic Research",
            "published_at": "",
            "url": "https://research.example.test/long",
            "excerpt": "authentication " + ("x" * 4_100),
            "char_start": 0,
            "char_end": 4_115,
        }
        store = Mock()
        store.search.return_value = [fake_hit]
        provider = Mock()
        provider.generate_json.return_value = self._model_result(["e2"], cves=[])

        result = analyze_search_results(store, "authentication", provider, "mock-model")

        prompt = provider.generate_json.call_args.args[1]
        self.assertIn("x" * 100, prompt)
        self.assertEqual(result["results"][0]["analysis"]["evidence"], [citation])



if __name__ == "__main__":
    unittest.main()
