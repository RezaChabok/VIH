import os
import re
import sqlite3
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from vih_rag.store import (
    MAX_ARTICLE_WORDS,
    LocalRAGStore,
    RAGError,
    chunk_text,
    normalize_for_search,
)


def make_article(article_id="article-1", text="A sample vulnerability advisory with evidence."):
    return {
        "article_id": article_id,
        "title": "Security advisory",
        "source": "Example Research",
        "url": f"https://research.example.test/{article_id}",
        "published_at": "2026-12-08T09:00:00Z",
        "text": text,
    }


class LocalRAGStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "rag.sqlite3"
        self.store = LocalRAGStore(self.db_path)

    def tearDown(self):
        self.store.close()
        self.temp_dir.cleanup()

    def test_url_with_empty_normalized_hostname_is_rejected(self):
        article = make_article("empty-host-1", "source-backed evidence")
        article["url"] = "https://./"

        with self.assertRaisesRegex(RAGError, "hostname"):
            self.store.ingest_article(article)

    def test_article_id_rejects_delimiters_that_make_citations_ambiguous(self):
        article = make_article("article#chunk-2", "source-backed evidence")

        with self.assertRaisesRegex(RAGError, "Article id"):
            self.store.ingest_article(article)

    def test_overlong_single_word_is_rejected_before_fts_indexing(self):
        article = make_article("long-token-1", "x" * (16_384 + 1))

        with self.assertRaisesRegex(RAGError, "token"):
            self.store.ingest_article(article)

    def test_search_normalization_uses_shared_nfkc_and_persian_forms(self):
        self.assertEqual(normalize_for_search("ＳＱＬ ي ك"), "SQL ی ک")

    def test_open_rebuilds_old_index_after_shared_normalization_upgrade(self):
        article = make_article("legacy-nfkc-1", "ＦｕｌｌｗｉｄｔｈMarker remains evidence")
        self.store.ingest_article(article)
        chunk_id = self.store._db.execute(
            "SELECT id FROM chunks WHERE article_id = ?", (article["article_id"],)
        ).fetchone()[0]
        with self.store._db:
            self.store._db.execute(
                "UPDATE chunks SET search_text = ? WHERE id = ?",
                (article["text"], chunk_id),
            )
            self.store._db.execute(
                "UPDATE chunks_fts SET body = ? WHERE rowid = ?",
                (article["text"], chunk_id),
            )
            self.store._db.execute(
                "INSERT OR REPLACE INTO schema_meta (key, value) VALUES (?, ?)",
                ("normalization_version", "1"),
            )
        self.store.close()
        self.store = LocalRAGStore(self.db_path)

        results = self.store.search("FullwidthMarker")

        self.assertEqual([row["article_id"] for row in results], ["legacy-nfkc-1"])

    def test_persian_arabic_variants_retrieve_original_source_text(self):
        source_text = "یادگیری کد و امنیت شبکه"
        self.store.ingest_article(make_article("persian-1", source_text))

        results = self.store.search("يادگيري كد")

        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["excerpt"], source_text)
        self.assertEqual(results[0]["citation"], "[persian-1#chunk-1]")

    def test_compact_profile_enforces_a_smaller_article_budget(self):
        compact_store = LocalRAGStore(self.db_path, profile="compact")
        try:
            oversized_for_compact = " ".join(["x" * 13_000] * 42)
            with self.assertRaises(RAGError):
                compact_store.ingest_article(make_article("compact-limit-1", oversized_for_compact))
            count = compact_store._db.execute("SELECT COUNT(*) FROM articles").fetchone()[0]
            self.assertEqual(count, 0)
        finally:
            compact_store.close()

    def test_reingest_is_idempotent_and_changed_body_replaces_old_index_terms(self):
        original = make_article("stable-1", "needleold appears in this advisory")
        self.assertEqual(self.store.ingest_article(original)["status"], "inserted")
        self.assertEqual(self.store.ingest_article(original)["status"], "unchanged")

        updated = dict(original, text="needlenew replaces the previous advisory text")
        self.assertEqual(self.store.ingest_article(updated)["status"], "updated")
        self.assertEqual(self.store.search("needleold"), [])
        self.assertEqual(self.store.search("needlenew")[0]["article_id"], "stable-1")

    def test_chunker_stops_word_scan_at_the_first_token_over_limit(self):
        class FakeWordMatch:
            def __init__(self, index):
                self.index = index

            def start(self):
                return self.index

            def end(self):
                return self.index + 1

            def group(self):
                return "x"

        class CountingPattern:
            def __init__(self):
                self.yielded = 0

            def finditer(self, _text):
                for index in range(MAX_ARTICLE_WORDS + 100):
                    self.yielded += 1
                    yield FakeWordMatch(index)

        pattern = CountingPattern()
        with patch("rag_core.chunking._WORD_RE", pattern), self.assertRaisesRegex(
            RAGError, "word-count"
        ):
            chunk_text("bounded test")

        self.assertEqual(pattern.yielded, MAX_ARTICLE_WORDS + 1)

    def test_chunking_preserves_source_offsets_and_configured_overlap(self):
        source_text = " ".join(f"word{index}" for index in range(800))
        chunks = chunk_text(source_text)
        words = list(re.finditer(r"\S+", source_text))

        self.assertEqual([len(chunk.text.split()) for chunk in chunks], [400, 400, 120])
        self.assertEqual(chunks[0].char_start, words[0].start())
        self.assertEqual(chunks[0].char_end, words[399].end())
        self.assertEqual(chunks[1].char_start, words[340].start())
        self.assertEqual(chunks[1].text, source_text[chunks[1].char_start:chunks[1].char_end])
        self.assertEqual(chunks[2].text.split()[0], "word680")

    def test_rebuild_rolls_back_fts_deletion_on_invalid_stored_metadata(self):
        self.store.ingest_article(make_article("corrupt-1", "rollbackmarker remains indexed"))
        self.store._db.execute(
            "UPDATE articles SET title = ? WHERE article_id = ?",
            (sqlite3.Binary(b"\\xff"), "corrupt-1"),
        )

        with self.assertRaisesRegex(RAGError, "must be a string"):
            self.store.rebuild_index()

        self.assertFalse(self.store._db.in_transaction)
        self.assertEqual(self.store.search("rollbackmarker")[0]["article_id"], "corrupt-1")

    def test_rebuild_restores_search_from_canonical_chunks(self):
        self.store.ingest_article(make_article("rebuild-1", "localindexmarker is searchable"))
        self.assertEqual(self.store.rebuild_index(), 1)

        results = self.store.search("localindexmarker")

        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["article_id"], "rebuild-1")

    def test_existing_unmarked_empty_database_is_refused_without_initialization(self):
        empty_path = Path(self.temp_dir.name) / "preexisting-empty.sqlite3"
        with sqlite3.connect(empty_path):
            pass
        os.chmod(empty_path, 0o600)

        with self.assertRaisesRegex(RAGError, "unmarked"):
            LocalRAGStore(empty_path)

        with sqlite3.connect(empty_path) as connection:
            self.assertEqual(connection.execute("PRAGMA user_version").fetchone()[0], 0)
            self.assertEqual(
                connection.execute(
                    "SELECT name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'"
                ).fetchall(),
                [],
            )

    def test_world_writable_database_parent_is_rejected_before_creation(self):
        shared_parent = Path(self.temp_dir.name) / "shared"
        shared_parent.mkdir()
        os.chmod(shared_parent, 0o777)
        database_path = shared_parent / "rag.sqlite3"

        with self.assertRaisesRegex(RAGError, "private"):
            LocalRAGStore(database_path)

        self.assertFalse(database_path.exists())
        os.chmod(shared_parent, 0o700)

    def test_unrelated_nonempty_database_is_refused_without_modification(self):
        legacy_path = Path(self.temp_dir.name) / "legacy.sqlite3"
        with sqlite3.connect(legacy_path) as connection:
            connection.execute("CREATE TABLE sqliteXlegacy (value TEXT NOT NULL)")
            connection.execute("INSERT INTO sqliteXlegacy VALUES ('preserve me')")
        os.chmod(legacy_path, 0o600)

        with self.assertRaisesRegex(RAGError, "not empty"):
            LocalRAGStore(legacy_path)

        with sqlite3.connect(legacy_path) as connection:
            self.assertEqual(connection.execute("SELECT value FROM sqliteXlegacy").fetchone()[0], "preserve me")

    def test_created_database_has_private_file_permissions(self):
        self.assertEqual(stat.S_IMODE(self.db_path.stat().st_mode), 0o600)

    def test_search_returns_only_best_chunk_per_article(self):
        words = [f"word{index}" for index in range(900)]
        words[10] = "retrievalmarker"
        words[500] = "retrievalmarker"
        self.store.ingest_article(make_article("multi-chunk-1", " ".join(words)))

        results = self.store.search("retrievalmarker")

        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["article_id"], "multi-chunk-1")
        self.assertIn("retrievalmarker", results[0]["excerpt"])

    def test_query_syntax_is_literalized_and_no_match_returns_empty(self):
        self.store.ingest_article(make_article("query-1", "CVE-2026-12345 is mentioned here"))

        results = self.store.search('CVE-2026-12345" OR *')

        self.assertEqual(results, [])


if __name__ == "__main__":
    unittest.main()
