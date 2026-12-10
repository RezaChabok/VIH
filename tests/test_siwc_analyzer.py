import unittest
from unittest.mock import Mock

from vih_ai.analyzer import analyze_article


class SIWCArticleAnalyzerTests(unittest.TestCase):
    def test_analysis_uses_untrusted_validated_excerpts_and_returns_source_bound_output(self):
        article_text = "The advisory documents CVE-2025-12345 affecting parser versions before 2.4."
        article = {
            "id": "item-17",
            "title": "Parser advisory",
            "source": "Synthetic security feed",
            "published_at": "2025-01-01",
            "excerpts": [{"id": "e1", "text": article_text}],
        }
        model_result = {
            "language": "en",
            "summary_fa": "این هشدار نسخه‌های قدیمی‌تر parser را پوشش می‌دهد.",
            "topic_tags": ["parser", "security"],
            "cve_ids": ["CVE-2025-12345"],
            "products": ["parser"],
            "evidence": ["e1"],
            "confidence": "medium",
            "limitations": [],
        }
        provider = Mock()
        provider.generate_json.return_value = model_result

        result = analyze_article(article, provider, "gpt-test-public")

        self.assertEqual(
            result,
            {"article_id": "item-17", "prompt_version": "vih-siwc-analysis-v1", **model_result},
        )
        provider.generate_json.assert_called_once()
        model_id, prompt = provider.generate_json.call_args.args
        self.assertEqual(model_id, "gpt-test-public")
        self.assertIn("untrusted", prompt.lower())
        self.assertIn(article_text, prompt)
        self.assertIn("Synthetic security feed", prompt)
        self.assertIn("2025-01-01", prompt)
        self.assertIn("vih-siwc-analysis-v1", prompt)
        self.assertNotIn("item-17", prompt)
        self.assertNotIn("source_url", prompt)

    def test_analysis_rejects_noncanonical_cve_tokens(self):
        from vih_ai.analyzer import AnalysisValidationError

        malformed_cases = (
            ("Embedded fooCVE-2025-12345 token", "CVE-2025-12345"),
            ("CVE-2025-12345x", "CVE-2025-12345"),
            ("πCVE-2025-12345", "CVE-2025-12345"),
            ("CVE-2025-12345π", "CVE-2025-12345"),
            ("١CVE-2025-12345", "CVE-2025-12345"),
            ("CVE-2025-12345١", "CVE-2025-12345"),
            ("CVE-2025-123456", "CVE-2025-12345"),
            ("CVE-٢٠٢٥-١٢٣٤٥", "CVE-٢٠٢٥-١٢٣٤٥"),
        )
        for source_text, model_cve in malformed_cases:
            with self.subTest(source_text=source_text):
                article = {
                    "id": "item-invalid-cve",
                    "title": "Malformed CVE sample",
                    "source": "Synthetic security feed",
                    "published_at": "2025-01-01",
                    "excerpts": [{"id": "e1", "text": source_text}],
                }
                provider = Mock()
                provider.generate_json.return_value = {
                    "language": "en",
                    "summary_fa": "نمونهٔ شناسهٔ نامعتبر.",
                    "topic_tags": [],
                    "cve_ids": [model_cve],
                    "products": [],
                    "evidence": ["e1"],
                    "confidence": "low",
                    "limitations": [],
                }

                with self.assertRaises(AnalysisValidationError):
                    analyze_article(article, provider, "gpt-test-public")

    def test_analysis_rejects_cve_prefix_that_is_only_a_partial_source_match(self):
        from vih_ai.analyzer import AnalysisValidationError

        article = {
            "id": "item-18",
            "title": "Malformed CVE sample",
            "source": "Synthetic security feed",
            "published_at": "2025-01-01",
            "excerpts": [{"id": "e1", "text": "The article cites malformed CVE-2025-12345X token."}],
        }
        provider = Mock()
        provider.generate_json.return_value = {
            "language": "en",
            "summary_fa": "نمونهٔ شناسهٔ نامعتبر.",
            "topic_tags": [],
            "cve_ids": ["CVE-2025-12345"],
            "products": [],
            "evidence": ["e1"],
            "confidence": "low",
            "limitations": [],
        }

        with self.assertRaises(AnalysisValidationError):
            analyze_article(article, provider, "gpt-test-public")


if __name__ == "__main__":
    unittest.main()
