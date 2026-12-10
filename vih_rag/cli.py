"""Standalone local-only CLI for the VIH FTS5 RAG retrieval MVP."""

from __future__ import annotations

import argparse
import json
from collections.abc import Sequence
from pathlib import Path

from vih_rag.resources import PROFILE_NAMES, ResourceProfile, resolve_resource_profile
from vih_rag.store import LocalRAGStore, RAGError, validate_article

INPUT_METADATA_ALLOWANCE_BYTES = 64 * 1024


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Local FTS5 retrieval over manually selected VIH articles; no network or model calls"
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    ingest = subparsers.add_parser("ingest", help="index one local JSON article")
    ingest.add_argument("--db", required=True, help="dedicated local RAG SQLite file (not the VIH application DB)")
    ingest.add_argument("--input", required=True, help="UTF-8 JSON article file")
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
    return parser


def _load_article_file(path: str, profile: ResourceProfile) -> dict:
    max_input_file_bytes = profile.max_article_bytes + INPUT_METADATA_ALLOWANCE_BYTES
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
    if not isinstance(value, dict):
        raise RAGError("Article input file must contain one JSON object")
    return validate_article(value, max_article_bytes=profile.max_article_bytes)


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        if args.db == ":memory:":
            raise RAGError("CLI requires a persistent file path; :memory: is lost when the command exits")
        profile = resolve_resource_profile(args.profile)
        if args.command == "ingest":
            article = _load_article_file(args.input, profile)
            with LocalRAGStore(args.db, profile=profile) as store:
                result = store.ingest_article(article)
            print(json.dumps(result, ensure_ascii=False, sort_keys=True))
            return 0

        db_path = Path(args.db).expanduser()
        if not db_path.is_file():
            raise RAGError("Local RAG database does not exist; ingest an article first")

        with LocalRAGStore(db_path, profile=profile) as store:
            if args.command == "search":
                results = store.search(args.query, limit=args.limit)
                output = {
                    "mode": "local_fts5_retrieval",
                    "profile": profile.name,
                    "results": results,
                }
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
