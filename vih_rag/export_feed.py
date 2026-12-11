"""Export newly collected VIH feed records as a local-RAG JSON bundle."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
from typing import Any

from database import Post, Tweet, get_session
from vih_rag.cli import MAX_BATCH_ARTICLES, MAX_BATCH_INPUT_BYTES
from vih_rag.store import RAGError, validate_article


def _read_feed_rows() -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    session = get_session()
    try:
        tweets = [
            (str(tweet_id), text or "")
            for tweet_id, text in session.query(Tweet.id, Tweet.text).all()
        ]
        posts = [
            (str(link), title or "")
            for link, title in session.query(Post.link, Post.title).all()
        ]
        return tweets, posts
    finally:
        session.close()


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    os.replace(temporary, path)


def snapshot(path: str) -> int:
    tweets, posts = _read_feed_rows()
    _write_json(
        Path(path),
        {
            "tweet_ids": sorted({tweet_id for tweet_id, _ in tweets}),
            "post_urls": sorted({url for url, _ in posts}),
        },
    )
    return 0


def _load_snapshot(path: str) -> tuple[set[str], set[str]]:
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("Could not read the pre-run feed snapshot") from exc
    if not isinstance(value, dict):
        raise ValueError("Pre-run feed snapshot has an invalid format")
    tweet_ids = value.get("tweet_ids")
    post_urls = value.get("post_urls")
    if not isinstance(tweet_ids, list) or not all(isinstance(item, str) for item in tweet_ids):
        raise ValueError("Pre-run tweet snapshot has an invalid format")
    if not isinstance(post_urls, list) or not all(isinstance(item, str) for item in post_urls):
        raise ValueError("Pre-run post snapshot has an invalid format")
    return set(tweet_ids), set(post_urls)


def export(snapshot_path: str, output_path: str) -> int:
    prior_tweet_ids, prior_post_urls = _load_snapshot(snapshot_path)
    tweets, posts = _read_feed_rows()
    articles: list[dict[str, str]] = []

    for tweet_id, text in tweets:
        article_text = text.strip()
        if tweet_id in prior_tweet_ids or not article_text:
            continue
        title = next((line.strip() for line in article_text.splitlines() if line.strip()), "")
        articles.append(
            {
                "article_id": f"x:{tweet_id}",
                "title": (title or f"X post {tweet_id}")[:500],
                "source": "X/Twitter",
                "url": f"https://x.com/i/status/{tweet_id}",
                "published_at": "",
                "text": article_text,
            }
        )

    for url, title in posts:
        normalized_title = title.strip()
        if url in prior_post_urls or not url.strip() or not normalized_title:
            continue
        stable_id = hashlib.sha256(url.encode("utf-8")).hexdigest()[:40]
        articles.append(
            {
                "article_id": f"medium:{stable_id}",
                "title": normalized_title[:500],
                "source": "Medium",
                "url": url,
                "published_at": "",
                # The current VIH Post table stores only title and URL.
                "text": normalized_title[:500],
            }
        )

    articles.sort(key=lambda article: article["article_id"])
    if len(articles) > MAX_BATCH_ARTICLES:
        raise ValueError(f"New feed exceeds the {MAX_BATCH_ARTICLES}-article RAG bundle limit")
    articles = [validate_article(article, max_article_bytes=512 * 1024) for article in articles]
    serialized = json.dumps(articles, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    if len(serialized.encode("utf-8")) > MAX_BATCH_INPUT_BYTES:
        raise ValueError("New feed exceeds the 32 MiB RAG bundle limit")
    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_name(output.name + ".tmp")
    temporary.write_text(serialized, encoding="utf-8")
    os.replace(temporary, output)
    github_output = os.environ.get("GITHUB_OUTPUT")
    if github_output:
        with Path(github_output).open("a", encoding="utf-8") as handle:
            handle.write(f"article_count={len(articles)}\n")
    print(f"Exported {len(articles)} new RAG article(s) to {output.name}")
    return 0


def send(path: str) -> int:
    from bot.telegram_bot import SecurityBot

    if not SecurityBot().send_document(path, bot_number=1):
        return 1
    print("RAG JSON document sent to the configured Telegram chat")
    return 0


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Export new VIH feed rows for local RAG ingestion")
    commands = parser.add_subparsers(dest="command", required=True)

    snapshot_command = commands.add_parser("snapshot", help="save current feed IDs before a feed run")
    snapshot_command.add_argument("--output", required=True, help="snapshot JSON output path")

    export_command = commands.add_parser("export", help="write new feed rows as a RAG JSON bundle")
    export_command.add_argument("--snapshot-before", required=True, help="snapshot created before the feed run")
    export_command.add_argument("--output", required=True, help="RAG JSON output path")

    send_command = commands.add_parser("send", help="send a JSON bundle to the configured Telegram chat")
    send_command.add_argument("--input", required=True, help="JSON bundle path")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        if args.command == "snapshot":
            return snapshot(args.output)
        if args.command == "export":
            return export(args.snapshot_before, args.output)
        if args.command == "send":
            return send(args.input)
    except (OSError, RAGError, ValueError) as exc:
        print(f"RAG feed export failed: {exc}")
        return 2
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
