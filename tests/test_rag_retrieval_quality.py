import json
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path

from rag_core.evaluation import evaluate_rankings, load_dataset
from vih_rag.store import LocalRAGStore


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
DATASET_PATH = REPOSITORY_ROOT / "benchmarks" / "datasets" / "security-advisories-v1.json"
LATENCY_REPEATS = 10


class SyntheticRetrievalQualityTests(unittest.TestCase):
    def test_versioned_synthetic_fts5_baseline(self):
        dataset = load_dataset(DATASET_PATH)
        article_ids = {row["article_id"]: row["id"] for row in dataset["documents"]}
        latencies_ms = []

        with tempfile.TemporaryDirectory() as directory:
            database_path = Path(directory) / "vih-retrieval-evaluation.sqlite3"
            with LocalRAGStore(database_path, profile="compact") as store:
                for document in dataset["documents"]:
                    article = {
                        key: document[key]
                        for key in ("article_id", "title", "source", "url", "text", "published_at")
                    }
                    if article["article_id"] == dataset["lifecycle"]["revise_article_id"]:
                        old_article = dict(article)
                        old_article["text"] = "OldBenchmarkRevisionToken is obsolete synthetic content."
                        self.assertEqual(store.ingest_article(old_article)["status"], "inserted")
                        self.assertEqual(store.ingest_article(article)["status"], "updated")
                        self.assertEqual(store.search("OldBenchmarkRevisionToken"), [])
                        continue
                    store.ingest_article(article)

                first = dataset["documents"][0]
                repeated = {
                    key: first[key]
                    for key in ("article_id", "title", "source", "url", "text", "published_at")
                }
                self.assertEqual(store.ingest_article(repeated)["status"], "unchanged")

                rankings = {}
                for query in dataset["queries"]:
                    results = store.search(query["text"], limit=5)
                    for _ in range(LATENCY_REPEATS):
                        started = time.perf_counter()
                        store.search(query["text"], limit=5)
                        latencies_ms.append((time.perf_counter() - started) * 1000)
                    rankings[query["id"]] = [article_ids[row["article_id"]] for row in results]
                    for result in results:
                        document = next(
                            row for row in dataset["documents"]
                            if row["article_id"] == result["article_id"]
                        )
                        self.assertEqual(
                            document["text"][result["char_start"]:result["char_end"]],
                            result["excerpt"],
                        )
                        self.assertEqual(result["citation"], f"[{result['chunk_id']}]")

                with store._db as connection:
                    integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]

        report = evaluate_rankings(dataset, rankings, ks=(1, 3, 5))
        report["latency_ms"] = {
            "mean": sum(latencies_ms) / len(latencies_ms),
            "p95": sorted(latencies_ms)[max(0, int(len(latencies_ms) * 0.95 + 0.5) - 1)],
            "samples": len(latencies_ms),
        }
        report["sqlite_integrity"] = integrity

        self.assertEqual(integrity, "ok")
        self.assertGreater(report["answerable_count"], 0)
        self.assertGreater(report["unanswerable_count"], 0)
        self.assertEqual(len(rankings), len(dataset["queries"]))
        summary = {
            "dataset_id": report["dataset_id"],
            "version": report["version"],
            "query_count": report["query_count"],
            "answerable_count": report["answerable_count"],
            "unanswerable_count": report["unanswerable_count"],
            "metrics": report["metrics"],
            "by_category": {
                category: result["metrics"]
                for category, result in report["by_category"].items()
            },
            "latency_ms": report["latency_ms"],
            "sqlite_integrity": report["sqlite_integrity"],
        }
        print("\nRetrieval baseline (synthetic only):")
        print(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True))


if __name__ == "__main__":
    unittest.main()
