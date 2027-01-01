"""Standalone local-only CLI for the VIH FTS5 RAG retrieval MVP."""

from __future__ import annotations

import argparse
import json
from collections.abc import Sequence
from pathlib import Path

from vih_rag.resources import PROFILE_NAMES, ResourceProfile, resolve_resource_profile
from vih_rag.store import LocalRAGStore, RAGError, validate_article

INPUT_METADATA_ALLOWANCE_BYTES = 64 * 1024
MAX_BATCH_INPUT_BYTES = 32 * 1024 * 1024
MAX_BATCH_ARTICLES = 5000


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Local FTS5 retrieval over manually selected VIH articles; no network or model calls"
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    ingest = subparsers.add_parser("ingest", help="index one local JSON article or bundle")
    ingest.add_argument("--db", required=True, help="dedicated local RAG SQLite file (not the VIH application DB)")
    ingest.add_argument("--input", required=True, help="UTF-8 JSON article object or array file")
    ingest.add_argument(
        "--profile",
        choices=PROFILE_NAMES,
        default="auto",
        help="resource budget: auto-detect (default), compact, balanced, or performance",
    )

    search = subparsers.add_parser("search", help="retrieve cited local evidence with FTS5")
    search.add_argument("--db", required=True, help="existing local RAG SQLite file")
    search.add_argument("--query", required=True, help="search terms; all normalized terms must match")
    search.add_argument("--limit", type=int, default=5, help="result count up to the selected profile limit (default: 5)")
    search.add_argument(
        "--profile",
        choices=PROFILE_NAMES,
        default="auto",
        help="resource budget: auto-detect (default), compact, balanced, or performance",
    )

    rebuild = subparsers.add_parser("rebuild", help="rebuild the derived FTS5 index from stored chunks")
    rebuild.add_argument("--db", required=True, help="existing local RAG SQLite file")
    rebuild.add_argument(
        "--profile",
        choices=PROFILE_NAMES,
        default="auto",
        help="resource budget: auto-detect (default), compact, balanced, or performance",
    )
    ask = subparsers.add_parser("ask", help="format retrieval-only evidence; never calls a model or network")
    ask.add_argument("--db", required=True, help="existing local RAG SQLite file")
    ask.add_argument("--query", required=True, help="search terms")
    ask.add_argument("--limit", type=int, default=5)
    ask.add_argument("--language", choices=("fa", "en"), default="fa")
    ask.add_argument("--profile", choices=PROFILE_NAMES, default="auto")
    return parser


def _load_article_file(path: str, profile: ResourceProfile) -> dict | list[dict]:
    max_input_file_bytes = max(
        profile.max_article_bytes + INPUT_METADATA_ALLOWANCE_BYTES,
        MAX_BATCH_INPUT_BYTES,
    )
    try:
        article_path = Path(path).expanduser()
        if not article_path.is_file():
            raise RAGError("Selected input path is not a regular file")
        with article_path.open("rb") as handle:
            raw = handle.read(max_input_file_bytes + 1)
    except RAGError:
        raise
    except OSError as exc:
        raise RAGError("Could not read the selected article input file") from exc
    if len(raw) > max_input_file_bytes:
        raise RAGError("Article input file exceeds the selected profile's size limit")
    try:
        value = json.loads(raw.decode("utf-8", errors="strict"))
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as exc:
        raise RAGError("Article input file must contain valid UTF-8 JSON within the parser nesting limit") from exc
    if isinstance(value, dict):
        return validate_article(value, max_article_bytes=profile.max_article_bytes)
    if isinstance(value, list):
        if len(value) > MAX_BATCH_ARTICLES:
            raise RAGError(f"Article bundle exceeds the {MAX_BATCH_ARTICLES}-article limit")
        return [
            validate_article(article, max_article_bytes=profile.max_article_bytes)
            for article in value
        ]
    raise RAGError("Article input file must contain one JSON object or an array of article objects")


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        if args.db == ":memory:":
            raise RAGError("CLI requires a persistent file path; :memory: is lost when the command exits")
        profile = resolve_resource_profile(args.profile)
        if args.command == "ingest":
            loaded = _load_article_file(args.input, profile)
            is_bundle = isinstance(loaded, list)
            articles = loaded if is_bundle else [loaded]
            if not articles:
                print(json.dumps({"status": "empty", "article_count": 0}, sort_keys=True))
                return 0
            with LocalRAGStore(args.db, profile=profile) as store:
                results = [store.ingest_article(article) for article in articles]
            result = (
                {"status": "ingested", "article_count": len(results), "results": results}
                if is_bundle
                else results[0]
            )
            print(json.dumps(result, ensure_ascii=False, sort_keys=True))
            return 0

        db_path = Path(args.db).expanduser()
        if not db_path.is_file():
            raise RAGError("Local RAG database does not exist; ingest an article first")

        with LocalRAGStore(db_path, profile=profile) as store:
            if args.command in {"search", "ask"}:
                results = store.search(args.query, limit=args.limit)
                output = {
                    "mode": "local_fts5_retrieval",
                    "profile": profile.name,
                    "results": results,
                }
                if args.command == "ask":
                    from vih_rag.assistant import answer_from_retrieval
                    output = answer_from_retrieval(store, args.query, limit=args.limit, language=args.language)
            elif args.command == "rebuild":
                count = store.rebuild_index()
                output = {"status": "rebuilt", "indexed_chunks": count, "profile": profile.name}
            else:
                parser.error("Unsupported RAG command")
                return 2
        print(json.dumps(output, ensure_ascii=False, sort_keys=True))
        return 0
    except (RAGError, OSError, ValueError) as exc:
        print(f"Error: {exc}")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
