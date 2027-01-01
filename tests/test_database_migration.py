import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class DatabaseMigrationTests(unittest.TestCase):
    def test_import_preserves_legacy_schema_and_explicit_migration_keeps_rows(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "legacy.db"
            with sqlite3.connect(path) as db:
                db.executescript("""
                    CREATE TABLE posts(link TEXT PRIMARY KEY, title TEXT);
                    INSERT INTO posts VALUES ('https://example.org/', 'title');
                """)
            env = dict(os.environ, DATABASE_URL=f"sqlite:///{path}")
            subprocess.run([sys.executable, "-B", "-c", "import database"], env=env, check=True)
            with sqlite3.connect(path) as db:
                self.assertEqual(len(db.execute("PRAGMA table_info(posts)").fetchall()), 2)
            for _ in range(2):
                subprocess.run([sys.executable, "-B", "-m", "database"], env=env, check=True)
            with sqlite3.connect(path) as db:
                self.assertEqual(db.execute("SELECT title,content FROM posts").fetchone(), ("title", None))
                columns = {row[1] for row in db.execute("PRAGMA table_info(posts)")}
                self.assertTrue({"source", "published_at", "content_sha256"}.issubset(columns))
