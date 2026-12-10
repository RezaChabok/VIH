"""Offline article ingestion and SQLite FTS5 retrieval for VIH."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import stat
from collections.abc import Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from rag_core.chunking import WHITESPACE_CHUNKER_VERSION, TextChunk, chunk_text as shared_chunk_text
from rag_core.normalization import NORMALIZATION_VERSION, normalize_search_text
from rag_core.retrieval import build_fts5_query

from vih_rag.resources import ResourceProfile, resolve_resource_profile

SCHEMA_VERSION = 1
APPLICATION_ID = 0x56494852
CHUNKER_VERSION = WHITESPACE_CHUNKER_VERSION
CHUNK_TARGET_WORDS = 400
CHUNK_OVERLAP_WORDS = 60
MAX_ARTICLE_BYTES = 2 * 1024 * 1024
MAX_ARTICLE_WORDS = 100_000
MAX_WORD_CHARACTERS = 16_384
MAX_CHUNKS_PER_ARTICLE = 512
MAX_SEARCH_QUERY_CHARACTERS = 512
MAX_SEARCH_TERMS = 40
MAX_SEARCH_RESULTS = 20

_REQUIRED_ARTICLE_FIELDS = {"article_id", "title", "source", "url", "text"}
_OPTIONAL_ARTICLE_FIELDS = {"published_at"}
_ARTICLE_ID_PATTERN = re.compile(r"[A-Za-z0-9._:-]{1,128}")


class RAGError(Exception):
    """An expected input, storage, or retrieval error."""


def normalize_for_search(text: str) -> str:
    """Normalize common Persian/Arabic variants while preserving source text."""
    if not isinstance(text, str):
        raise RAGError("Searchable text must be a string")
    return normalize_search_text(text)


def chunk_text(
    text: str,
    *,
    target_words: int = CHUNK_TARGET_WORDS,
    overlap_words: int = CHUNK_OVERLAP_WORDS,
    max_words: int = MAX_ARTICLE_WORDS,
    max_chunks: int = MAX_CHUNKS_PER_ARTICLE,
) -> list[TextChunk]:
    """Split source text into bounded overlapping whitespace-token chunks."""
    if not isinstance(text, str) or not text.strip():
        raise RAGError("Article text must not be empty")
    if (
        isinstance(target_words, bool)
        or isinstance(overlap_words, bool)
        or isinstance(max_words, bool)
        or isinstance(max_chunks, bool)
        or not isinstance(target_words, int)
        or not isinstance(overlap_words, int)
        or not isinstance(max_words, int)
        or not isinstance(max_chunks, int)
        or target_words < 1
        or overlap_words < 0
        or overlap_words >= target_words
        or max_words < 1
        or max_words > MAX_ARTICLE_WORDS
        or max_chunks < 1
        or max_chunks > MAX_CHUNKS_PER_ARTICLE
    ):
        raise RAGError("Chunk target and overlap are invalid")

    try:
        return shared_chunk_text(
            text,
            target_words=target_words,
            overlap_words=overlap_words,
            max_chunks=max_chunks,
            max_words=max_words,
            max_word_characters=MAX_WORD_CHARACTERS,
        )
    except ValueError as exc:
        message = str(exc)
        if "empty" in message:
            raise RAGError("Article text must not be empty") from exc
        if "word-count" in message:
            raise RAGError("Article exceeds the selected profile's word-count limit") from exc
        if "overlong token" in message:
            raise RAGError("Article contains a token that exceeds the local character limit") from exc
        if "too many chunks" in message:
            raise RAGError("Article would produce too many chunks for the selected profile") from exc
        raise RAGError("Chunk target and overlap are invalid") from exc


def validate_article(
    value: Any,
    *,
    max_article_bytes: int = MAX_ARTICLE_BYTES,
) -> dict[str, str]:
    """Validate the manual JSON ingestion contract and canonicalize its URL."""
    if (
        isinstance(max_article_bytes, bool)
        or not isinstance(max_article_bytes, int)
        or not 1 <= max_article_bytes <= MAX_ARTICLE_BYTES
    ):
        raise RAGError("Article byte limit is invalid")
    if not isinstance(value, Mapping):
        raise RAGError("Article input must be one JSON object")
    fields = set(value)
    if not _REQUIRED_ARTICLE_FIELDS.issubset(fields) or not fields.issubset(
        _REQUIRED_ARTICLE_FIELDS | _OPTIONAL_ARTICLE_FIELDS
    ):
        raise RAGError(
            "Article must contain article_id, title, source, url, text, and optional published_at"
        )

    article_id = _require_text(value["article_id"], 128, "Article id is invalid", single_line=True).strip()
    if not _ARTICLE_ID_PATTERN.fullmatch(article_id):
        raise RAGError("Article id must use only ASCII letters, digits, dot, underscore, colon, or hyphen")
    title = _require_text(value["title"], 500, "Article title is invalid")
    source = _require_text(value["source"], 200, "Article source is invalid", single_line=True)
    raw_url = _require_text(value["url"], 2048, "Article URL is invalid", single_line=True)
    article_text = _require_text(value["text"], max_article_bytes, "Article text is invalid")
    try:
        article_bytes = article_text.encode("utf-8", errors="strict")
    except UnicodeEncodeError as exc:
        raise RAGError("Article text must be valid UTF-8") from exc
    if len(article_bytes) > max_article_bytes:
        raise RAGError("Article text exceeds the selected profile's byte limit")

    published_at = value.get("published_at", "")
    if published_at is None:
        published_at = ""
    if not isinstance(published_at, str) or len(published_at) > 64 or any(
        not character.isprintable() and character not in "\t"
        for character in published_at
    ):
        raise RAGError("Article publication date is invalid")

    return {
        "article_id": article_id.strip(),
        "title": title.strip(),
        "source": source.strip(),
        "url": _canonicalize_url(raw_url.strip()),
        "published_at": published_at.strip(),
        "text": article_text,
    }


def _require_text(value: Any, maximum: int, message: str, *, single_line: bool = False) -> str:
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value) > maximum
        or any(
            not character.isprintable() and character not in "\n\r\t\u200c\u200d"
            for character in value
        )
        or (single_line and any(character in value for character in "\n\r\t"))
    ):
        raise RAGError(message)
    return value


def _canonicalize_url(value: str) -> str:
    try:
        parts = urlsplit(value)
        scheme = parts.scheme.lower()
        hostname = parts.hostname
        port = parts.port
    except ValueError as exc:
        raise RAGError("Article URL is invalid") from exc
    if (
        scheme not in {"http", "https"}
        or not hostname
        or parts.username is not None
        or parts.password is not None
    ):
        raise RAGError("Article URL must be an HTTP(S) URL without embedded credentials")

    host = hostname.lower().rstrip(".")
    if not host:
        raise RAGError("Article URL hostname is invalid")
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    default_port = 80 if scheme == "http" else 443
    netloc = host if port in (None, default_port) else f"{host}:{port}"
    return urlunsplit((scheme, netloc, parts.path or "/", parts.query, ""))


def _build_match_query(query: str) -> str:
    if not isinstance(query, str) or len(query) > MAX_SEARCH_QUERY_CHARACTERS:
        raise RAGError("Search query is missing or exceeds the 512-character limit")
    try:
        return build_fts5_query(
            query,
            max_characters=MAX_SEARCH_QUERY_CHARACTERS,
            max_terms=MAX_SEARCH_TERMS,
        )
    except ValueError as exc:
        if "at most" in str(exc):
            raise RAGError("Search query exceeds the 40-term local limit") from exc
        raise RAGError("Search query must contain at least one searchable term") from exc


class LocalRAGStore:
    """A separate, user-selected SQLite FTS5 store; never opens VIH's main DB."""

    def __init__(self, path: str | Path, *, profile: str | ResourceProfile = "auto"):
        if isinstance(profile, ResourceProfile):
            profile_request = profile.name
        else:
            profile_request = profile
        try:
            self.profile = resolve_resource_profile(profile_request)
        except ValueError as exc:
            raise RAGError(str(exc)) from exc
        raw_path = str(path)
        self.path: Path | None = None
        if raw_path == ":memory:":
            connection_path = raw_path
            allow_schema_creation = True
        else:
            raw_database_path = Path(path).expanduser()
            self.path = raw_database_path.parent.resolve(strict=False) / raw_database_path.name
            allow_schema_creation = self._prepare_private_database_file(self.path)
            connection_path = str(self.path)

        try:
            self._connection: sqlite3.Connection | None = sqlite3.connect(
                connection_path,
                timeout=5.0,
                isolation_level=None,
            )
            self._connection.row_factory = sqlite3.Row
            self._connection.execute("PRAGMA foreign_keys = ON")
            self._connection.execute("PRAGMA busy_timeout = 5000")
            self._connection.execute(f"PRAGMA cache_size = {-self.profile.sqlite_cache_kib}")
            self._initialize_schema(allow_create=allow_schema_creation)
        except RAGError:
            connection = getattr(self, "_connection", None)
            if connection is not None:
                connection.close()
            self._connection = None
            raise
        except sqlite3.Error as exc:
            connection = getattr(self, "_connection", None)
            if connection is not None:
                connection.close()
            self._connection = None
            raise RAGError("Could not initialize the local RAG database") from exc

    @staticmethod
    def _prepare_private_database_file(path: Path) -> bool:
        created = False
        try:
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            real_parent = path.parent.resolve(strict=True)
            if real_parent != path.parent or not real_parent.is_dir():
                raise RAGError("RAG database must use a real private parent directory")
            parent_info = real_parent.stat()
            if hasattr(os, "geteuid") and parent_info.st_uid != os.geteuid():
                raise RAGError("RAG database parent directory must be owned by the current user")
            if stat.S_IMODE(parent_info.st_mode) & 0o022:
                raise RAGError("RAG database parent directory must be private and not group/world writable")
            for ancestor in real_parent.parents:
                ancestor_mode = stat.S_IMODE(ancestor.stat().st_mode)
                if ancestor_mode & 0o022 and not ancestor_mode & stat.S_ISVTX:
                    raise RAGError("RAG database path crosses a shared writable parent directory")

            try:
                info = path.lstat()
            except FileNotFoundError:
                descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600)
                try:
                    if hasattr(os, "fchmod"):
                        os.fchmod(descriptor, 0o600)
                finally:
                    os.close(descriptor)
                info = path.lstat()
                created = True
        except RAGError:
            raise
        except OSError as exc:
            raise RAGError("Could not create the selected local RAG database file") from exc

        if not stat.S_ISREG(info.st_mode) or stat.S_ISLNK(info.st_mode):
            raise RAGError("RAG database path must be a regular, non-symlink file")
        if hasattr(os, "geteuid") and info.st_uid != os.geteuid():
            raise RAGError("RAG database file must be owned by the current user")
        if stat.S_IMODE(info.st_mode) & 0o077:
            raise RAGError("RAG database permissions are too broad; restrict the file to mode 0600")
        return created

    @property
    def _db(self) -> sqlite3.Connection:
        if self._connection is None:
            raise RAGError("Local RAG database is closed")
        return self._connection

    def _initialize_schema(self, *, allow_create: bool) -> None:
        connection = self._db
        version = int(connection.execute("PRAGMA user_version").fetchone()[0])
        application_id = int(connection.execute("PRAGMA application_id").fetchone()[0])
        if version == SCHEMA_VERSION:
            if application_id != APPLICATION_ID:
                raise RAGError("Selected SQLite file is not a VIH local RAG database")
            tables = {
                row[0]
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type IN ('table', 'view')"
                )
            }
            if not {"articles", "chunks", "chunks_fts", "schema_meta"}.issubset(tables):
                raise RAGError("Local RAG database schema is incomplete")
            self._upgrade_normalization_index()
            return
        if version != 0 or application_id not in (0, APPLICATION_ID):
            raise RAGError("Unsupported or unrelated SQLite database; refusing to modify it")
        user_tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type IN ('table', 'view')"
            )
            if not row[0].startswith("sqlite_")
        }
        if user_tables:
            raise RAGError("Selected SQLite database is not empty; refusing to modify it")
        if not allow_create:
            raise RAGError("Existing unmarked SQLite database; refusing to initialize it")

        try:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                "CREATE TABLE schema_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
            )
            connection.execute(
                "INSERT INTO schema_meta (key, value) VALUES ('schema_version', ?)",
                (str(SCHEMA_VERSION),),
            )
            connection.execute(
                "INSERT INTO schema_meta (key, value) VALUES ('normalization_version', ?)",
                (str(NORMALIZATION_VERSION),),
            )
            connection.execute(
                "CREATE TABLE articles ("
                "article_id TEXT PRIMARY KEY, title TEXT NOT NULL, source TEXT NOT NULL, "
                "url TEXT NOT NULL, published_at TEXT NOT NULL, article_text TEXT NOT NULL, "
                "content_sha256 TEXT NOT NULL, record_sha256 TEXT NOT NULL, ingested_at TEXT NOT NULL)"
            )
            connection.execute(
                "CREATE TABLE chunks ("
                "id INTEGER PRIMARY KEY, chunk_id TEXT NOT NULL UNIQUE, "
                "article_id TEXT NOT NULL REFERENCES articles(article_id) ON DELETE CASCADE, "
                "chunker_version TEXT NOT NULL, ordinal INTEGER NOT NULL, "
                "char_start INTEGER NOT NULL, char_end INTEGER NOT NULL, "
                "chunk_text TEXT NOT NULL, search_text TEXT NOT NULL, content_sha256 TEXT NOT NULL, "
                "UNIQUE(article_id, ordinal))"
            )
            connection.execute(
                "CREATE INDEX chunks_article_idx ON chunks(article_id, ordinal)"
            )
            connection.execute(
                "CREATE VIRTUAL TABLE chunks_fts USING fts5("
                "article_id UNINDEXED, title, source, url, published_at, body, "
                "tokenize='unicode61 remove_diacritics 0')"
            )
            connection.execute(f"PRAGMA application_id = {APPLICATION_ID}")
            connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            connection.commit()
        except sqlite3.Error as exc:
            if connection.in_transaction:
                connection.rollback()
            if "fts5" in str(exc).lower():
                raise RAGError("This Python SQLite build does not provide FTS5") from exc
            raise RAGError("Could not create the local RAG schema") from exc

    def _upgrade_normalization_index(self) -> None:
        connection = self._db
        row = connection.execute(
            "SELECT value FROM schema_meta WHERE key = 'normalization_version'"
        ).fetchone()
        try:
            current_version = int(row[0]) if row is not None else 1
        except (TypeError, ValueError) as exc:
            raise RAGError("Local RAG normalization version is invalid") from exc
        if current_version == NORMALIZATION_VERSION:
            return
        if current_version > NORMALIZATION_VERSION:
            raise RAGError("Local RAG normalization version is newer than this package")

        try:
            connection.execute("BEGIN IMMEDIATE")
            rows = connection.execute(
                "SELECT c.id, c.chunk_text, a.article_id, a.title, a.source, a.url, a.published_at "
                "FROM chunks c JOIN articles a ON a.article_id = c.article_id "
                "ORDER BY c.article_id, c.ordinal"
            ).fetchall()
            connection.execute("DELETE FROM chunks_fts")
            for item in rows:
                search_text = normalize_for_search(item["chunk_text"])
                connection.execute(
                    "UPDATE chunks SET search_text = ? WHERE id = ?",
                    (search_text, item["id"]),
                )
                connection.execute(
                    "INSERT INTO chunks_fts (rowid, article_id, title, source, url, published_at, body) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        item["id"], item["article_id"], normalize_for_search(item["title"]),
                        normalize_for_search(item["source"]), normalize_for_search(item["url"]),
                        normalize_for_search(item["published_at"]), search_text,
                    ),
                )
            connection.execute(
                "INSERT OR REPLACE INTO schema_meta (key, value) VALUES ('normalization_version', ?)",
                (str(NORMALIZATION_VERSION),),
            )
            connection.commit()
        except Exception as exc:
            if connection.in_transaction:
                connection.rollback()
            if isinstance(exc, RAGError):
                raise
            if isinstance(exc, sqlite3.Error):
                raise RAGError("Could not upgrade the local RAG normalization index") from exc
            raise

    def ingest_article(self, value: Any) -> dict[str, Any]:
        article = validate_article(value, max_article_bytes=self.profile.max_article_bytes)
        chunks = chunk_text(
            article["text"],
            max_words=self.profile.max_article_words,
            max_chunks=self.profile.max_chunks_per_article,
        )
        if not chunks or len(chunks) > self.profile.max_chunks_per_article:
            raise RAGError("Article produced an invalid number of search chunks")

        content_hash = hashlib.sha256(article["text"].encode("utf-8")).hexdigest()
        record_payload = {"article": article, "chunker_version": CHUNKER_VERSION}
        record_hash = hashlib.sha256(
            json.dumps(record_payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        connection = self._db
        try:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT record_sha256 FROM articles WHERE article_id = ?",
                (article["article_id"],),
            ).fetchone()
            if existing is not None and existing["record_sha256"] == record_hash:
                connection.commit()
                return {
                    "status": "unchanged",
                    "article_id": article["article_id"],
                    "chunk_count": len(chunks),
                    "profile": self.profile.name,
                }

            status = "inserted" if existing is None else "updated"
            if existing is not None:
                old_chunks = connection.execute(
                    "SELECT id FROM chunks WHERE article_id = ?",
                    (article["article_id"],),
                ).fetchall()
                for old_chunk in old_chunks:
                    connection.execute("DELETE FROM chunks_fts WHERE rowid = ?", (old_chunk["id"],))
                connection.execute("DELETE FROM articles WHERE article_id = ?", (article["article_id"],))

            # `datetime.UTC` is unavailable on the supported Python 3.10 runtime.
            ingested_at = datetime.now(timezone.utc).isoformat(timespec="seconds")  # noqa: UP017
            connection.execute(
                "INSERT INTO articles (article_id, title, source, url, published_at, article_text, "
                "content_sha256, record_sha256, ingested_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    article["article_id"], article["title"], article["source"], article["url"],
                    article["published_at"], article["text"], content_hash, record_hash, ingested_at,
                ),
            )
            indexed_metadata = (
                normalize_for_search(article["title"]),
                normalize_for_search(article["source"]),
                normalize_for_search(article["url"]),
                normalize_for_search(article["published_at"]),
            )
            for chunk in chunks:
                chunk_id = f"{article['article_id']}#chunk-{chunk.ordinal + 1}"
                search_text = normalize_for_search(chunk.text)
                chunk_hash = hashlib.sha256(chunk.text.encode("utf-8")).hexdigest()
                cursor = connection.execute(
                    "INSERT INTO chunks (chunk_id, article_id, chunker_version, ordinal, char_start, char_end, "
                    "chunk_text, search_text, content_sha256) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        chunk_id, article["article_id"], CHUNKER_VERSION, chunk.ordinal, chunk.char_start,
                        chunk.char_end, chunk.text, search_text, chunk_hash,
                    ),
                )
                connection.execute(
                    "INSERT INTO chunks_fts (rowid, article_id, title, source, url, published_at, body) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (cursor.lastrowid, article["article_id"], *indexed_metadata, search_text),
                )
            connection.commit()
            return {
                "status": status,
                "article_id": article["article_id"],
                "chunk_count": len(chunks),
                "profile": self.profile.name,
            }
        except RAGError:
            if connection.in_transaction:
                connection.rollback()
            raise
        except sqlite3.Error as exc:
            if connection.in_transaction:
                connection.rollback()
            raise RAGError("Could not ingest the article into the local RAG database") from exc
        except Exception:
            if connection.in_transaction:
                connection.rollback()
            raise

    def search(self, query: str, *, limit: int = 5) -> list[dict[str, Any]]:
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= self.profile.max_search_results
        ):
            raise RAGError(
                f"Search limit must be between 1 and {self.profile.max_search_results} for the {self.profile.name} profile"
            )
        match_query = _build_match_query(query)
        sql = (
            "WITH matching AS ("
            "SELECT c.chunk_id, c.article_id, c.chunker_version, c.ordinal, c.char_start, c.char_end, c.chunk_text, "
            "a.title, a.source, a.url, a.published_at, bm25(chunks_fts) AS score "
            "FROM chunks_fts JOIN chunks c ON c.id = chunks_fts.rowid "
            "JOIN articles a ON a.article_id = c.article_id "
            "WHERE chunks_fts MATCH ?), ranked AS ("
            "SELECT matching.*, ROW_NUMBER() OVER (PARTITION BY article_id "
            "ORDER BY score ASC, ordinal ASC) AS article_rank FROM matching) "
            "SELECT chunk_id, article_id, chunker_version, ordinal, char_start, char_end, chunk_text, title, source, "
            "url, published_at, score FROM ranked WHERE article_rank = 1 "
            "ORDER BY score ASC, article_id ASC LIMIT ?"
        )
        try:
            rows = self._db.execute(sql, (match_query, limit)).fetchall()
        except sqlite3.Error as exc:
            raise RAGError("Local FTS5 search failed") from exc
        return [
            {
                "article_id": row["article_id"],
                "chunk_id": row["chunk_id"],
                "chunker_version": row["chunker_version"],
                "citation": f"[{row['chunk_id']}]",
                "title": row["title"],
                "source": row["source"],
                "published_at": row["published_at"],
                "url": row["url"],
                "excerpt": row["chunk_text"],
                "char_start": row["char_start"],
                "char_end": row["char_end"],
                "score": float(row["score"]),
            }
            for row in rows
        ]

    def rebuild_index(self) -> int:
        """Rebuild the derived FTS5 table from canonical local chunks."""
        connection = self._db
        try:
            connection.execute("BEGIN IMMEDIATE")
            rows = connection.execute(
                "SELECT c.id, c.article_id, a.title, a.source, a.url, a.published_at, c.search_text "
                "FROM chunks c JOIN articles a ON a.article_id = c.article_id "
                "ORDER BY c.article_id, c.ordinal"
            ).fetchall()
            connection.execute("DELETE FROM chunks_fts")
            for row in rows:
                connection.execute(
                    "INSERT INTO chunks_fts (rowid, article_id, title, source, url, published_at, body) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        row["id"], row["article_id"], normalize_for_search(row["title"]),
                        normalize_for_search(row["source"]), normalize_for_search(row["url"]),
                        normalize_for_search(row["published_at"]), row["search_text"],
                    ),
                )
            connection.commit()
            return len(rows)
        except Exception as exc:
            if connection.in_transaction:
                connection.rollback()
            if isinstance(exc, RAGError):
                raise
            if isinstance(exc, sqlite3.Error):
                raise RAGError("Could not rebuild the local FTS5 index") from exc
            raise

    def close(self) -> None:
        if self._connection is not None:
            self._connection.close()
            self._connection = None

    def __enter__(self) -> LocalRAGStore:  # noqa: PYI034
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        self.close()
