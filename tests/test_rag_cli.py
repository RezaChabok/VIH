import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
ARTICLE = {
    "article_id": "advisory-2026-001",
    "title": "Authentication bypass in Example Gateway",
    "source": "Example Security Research",
    "url": "https://research.example.test/advisories/2026-001",
    "published_at": "2026-12-08T09:00:00Z",
    "text": (
        "Researchers confirmed an authentication bypass in Example Gateway. "
        "The issue is tracked as CVE-2026-12345. Affected versions require "
        "an upgrade and credential rotation."
    ),
}


class RAGCommandTests(unittest.TestCase):
    def test_cli_compact_profile_is_reported_and_caps_search_results(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            article_path = root / "article.json"
            database_path = root / "rag.sqlite3"
            article_path.write_text(json.dumps(ARTICLE, ensure_ascii=False), encoding="utf-8")

            ingest = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "vih_rag.cli",
                    "ingest",
                    "--db",
                    str(database_path),
                    "--input",
                    str(article_path),
                    "--profile",
                    "compact",
                ],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            self.assertEqual(ingest.returncode, 0, ingest.stderr)
            self.assertEqual(json.loads(ingest.stdout)["profile"], "compact")

            search = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "vih_rag.cli",
                    "search",
                    "--db",
                    str(database_path),
                    "--query",
                    "authentication bypass",
                    "--profile",
                    "compact",
                    "--limit",
                    "6",
                ],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            self.assertEqual(search.returncode, 2)
            self.assertIn("compact", search.stdout)

    def test_cli_exposes_manual_and_auto_resource_profiles(self):
        for command in ("ingest", "search", "rebuild"):
            with self.subTest(command=command):
                result = subprocess.run(
                    [sys.executable, "-m", "vih_rag.cli", command, "--help"],
                    cwd=REPO_ROOT,
                    capture_output=True,
                    text=True,
                    timeout=15,
                    check=False,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("--profile", result.stdout)
                self.assertIn("compact", result.stdout)
                self.assertIn("performance", result.stdout)

    def test_search_does_not_create_a_missing_database(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            database_path = Path(temp_dir) / "missing-rag.sqlite3"
            result = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "vih_rag.cli",
                    "search",
                    "--db",
                    str(database_path),
                    "--query",
                    "CVE-2026-12345",
                ],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )

            self.assertEqual(result.returncode, 2)
            self.assertIn("does not exist", result.stdout)
            self.assertFalse(database_path.exists())

    def test_deeply_nested_json_is_rejected_without_traceback_or_database_creation(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            article_path = root / "nested.json"
            database_path = root / "rag.sqlite3"
            article_path.write_text("[" * 1100 + "0" + "]" * 1100, encoding="utf-8")

            result = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "vih_rag.cli",
                    "ingest",
                    "--db",
                    str(database_path),
                    "--input",
                    str(article_path),
                ],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )

            self.assertEqual(result.returncode, 2)
            self.assertNotIn("Traceback", result.stderr)
            self.assertFalse(database_path.exists())

    def test_cli_rejects_ephemeral_memory_database(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            article_path = Path(temp_dir) / "article.json"
            article_path.write_text(json.dumps(ARTICLE, ensure_ascii=False), encoding="utf-8")
            result = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "vih_rag.cli",
                    "ingest",
                    "--db",
                    ":memory:",
                    "--input",
                    str(article_path),
                ],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )

            self.assertEqual(result.returncode, 2)
            self.assertIn("persistent", result.stdout)

    def test_invalid_article_is_rejected_before_creating_database(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            article_path = root / "invalid-article.json"
            database_path = root / "rag.sqlite3"
            invalid_article = dict(ARTICLE, url="file:///etc/passwd")
            article_path.write_text(json.dumps(invalid_article), encoding="utf-8")

            result = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "vih_rag.cli",
                    "ingest",
                    "--db",
                    str(database_path),
                    "--input",
                    str(article_path),
                ],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )

            self.assertEqual(result.returncode, 2)
            self.assertIn("HTTP(S)", result.stdout)
            self.assertFalse(database_path.exists())

    def test_local_ingest_and_search_returns_source_bound_citation(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            article_path = root / "article.json"
            database_path = root / "rag.sqlite3"
            article_path.write_text(json.dumps(ARTICLE, ensure_ascii=False), encoding="utf-8")

            ingest = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "vih_rag.cli",
                    "ingest",
                    "--db",
                    str(database_path),
                    "--input",
                    str(article_path),
                ],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            self.assertEqual(ingest.returncode, 0, ingest.stderr)
            self.assertEqual(json.loads(ingest.stdout)["status"], "inserted")

            rebuild = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "vih_rag.cli",
                    "rebuild",
                    "--db",
                    str(database_path),
                ],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            self.assertEqual(rebuild.returncode, 0, rebuild.stderr)
            self.assertEqual(json.loads(rebuild.stdout)["indexed_chunks"], 1)

            search = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "vih_rag.cli",
                    "search",
                    "--db",
                    str(database_path),
                    "--query",
                    "authentication bypass CVE-2026-12345",
                    "--limit",
                    "5",
                ],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            self.assertEqual(search.returncode, 0, search.stderr)
            results = json.loads(search.stdout)["results"]
            self.assertEqual(len(results), 1)
            self.assertEqual(results[0]["article_id"], ARTICLE["article_id"])
            self.assertEqual(results[0]["citation"], "[advisory-2026-001#chunk-1]")
            self.assertEqual(results[0]["chunker_version"], "whitespace-400-overlap-60-v1")
            self.assertEqual(results[0]["url"], ARTICLE["url"])
            self.assertIn("CVE-2026-12345", results[0]["excerpt"])


if __name__ == "__main__":
    unittest.main()
