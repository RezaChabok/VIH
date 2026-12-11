"""Export newly collected VIH feed records as a local-RAG JSON bundle."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import time
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import requests

from database import Post, Tweet, get_session
from url_identity import canonicalize_medium_url
from vih_rag.cli import MAX_BATCH_ARTICLES, MAX_BATCH_INPUT_BYTES
from vih_rag.store import RAGError, validate_article


MAX_SYNC_ARTICLE_BYTES = 256 * 1024
MAX_SYNC_BATCH_ARTICLES = 4
MAX_SYNC_BATCH_TEXT_BYTES = 1024 * 1024
MAX_SYNC_BUNDLE_ARTICLES = MAX_BATCH_ARTICLES
MAX_SYNC_BUNDLE_BYTES = MAX_BATCH_INPUT_BYTES


def _clean_untrusted_text(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    return "".join(
        character
        for character in value
        if character.isprintable() or character in "\n\r\t\u200c\u200d"
    )


def _bounded_article_text(value: Any) -> str:
    text = _clean_untrusted_text(value).strip()
    encoded = text.encode("utf-8")
    if len(encoded) <= MAX_SYNC_ARTICLE_BYTES:
        return text
    marker = "\n[Content truncated by VIH for TAPRepo sync]"
    allowance = MAX_SYNC_ARTICLE_BYTES - len(marker.encode("utf-8"))
    prefix = encoded[:allowance].decode("utf-8", errors="ignore").rstrip()
    return prefix + marker


def _read_feed_rows() -> tuple[list[tuple[str, str]], list[tuple[str, str, str]]]:
    session = get_session()
    try:
        tweets = [
            (str(tweet_id), text or "")
            for tweet_id, text in session.query(Tweet.id, Tweet.text).all()
        ]
        posts = [
            (str(link), title or "", content or "")
            for link, title, content in session.query(Post.link, Post.title, Post.content).order_by(Post.link).all()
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
            "post_urls": sorted(
                {
                    canonical
                    for url, _, _ in posts
                    if (canonical := canonicalize_medium_url(url)) is not None
                }
            ),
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
    normalized_post_urls = {
        canonical
        for url in post_urls
        if (canonical := canonicalize_medium_url(url)) is not None
    }
    return set(tweet_ids), normalized_post_urls


def export(snapshot_path: str, output_path: str) -> int:
    prior_tweet_ids, prior_post_urls = _load_snapshot(snapshot_path)
    tweets, posts = _read_feed_rows()
    articles: list[dict[str, str]] = []

    for tweet_id, text in tweets:
        article_text = _bounded_article_text(text)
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

    seen_post_urls = set()
    for raw_url, title, content in posts:
        url = canonicalize_medium_url(raw_url)
        normalized_title = _clean_untrusted_text(title).strip()
        if not url or url in prior_post_urls or url in seen_post_urls or not normalized_title:
            continue
        seen_post_urls.add(url)
        stable_id = hashlib.sha256(url.encode("utf-8")).hexdigest()[:40]
        article_text = _bounded_article_text(content) or normalized_title
        articles.append(
            {
                "article_id": f"medium:{stable_id}",
                "title": normalized_title[:500],
                "source": "Medium",
                "url": url,
                "published_at": "",
                "text": article_text,
            }
        )

    articles.sort(key=lambda article: article["article_id"])
    if len(articles) > MAX_BATCH_ARTICLES:
        raise ValueError(f"New feed exceeds the {MAX_BATCH_ARTICLES}-article RAG bundle limit")
    validated_articles = []
    for article in articles:
        try:
            validated_articles.append(
                validate_article(article, max_article_bytes=MAX_SYNC_ARTICLE_BYTES)
            )
        except RAGError as exc:
            raise ValueError(
                f"Feed article {article['article_id']} is invalid: {exc}"
            ) from exc
    articles = validated_articles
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


def _all_articles() -> list[dict[str, str]]:
    tweets, posts = _read_feed_rows()
    articles: list[dict[str, str]] = []
    for tweet_id, text in tweets:
        article_text = _bounded_article_text(text)
        if not article_text:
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
    seen_post_urls = set()
    for raw_url, title, content in posts:
        url = canonicalize_medium_url(raw_url)
        normalized_title = _clean_untrusted_text(title).strip()
        article_text = _bounded_article_text(content) or normalized_title
        if not url or url in seen_post_urls or not normalized_title or not article_text:
            continue
        seen_post_urls.add(url)
        stable_id = hashlib.sha256(url.encode("utf-8")).hexdigest()[:40]
        articles.append(
            {
                "article_id": f"medium:{stable_id}",
                "title": normalized_title[:500],
                "source": "Medium",
                "url": url,
                "published_at": "",
                "text": article_text,
            }
        )
    articles.sort(key=lambda article: article["article_id"])
    return [
        validate_article(article, max_article_bytes=MAX_SYNC_ARTICLE_BYTES)
        for article in articles
    ]


def _load_sync_state(path: Path) -> dict[str, str]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("Could not read the TAPRepo sync state") from exc
    if not isinstance(value, dict) or value.get("version") != 1 or not isinstance(value.get("articles"), dict):
        raise ValueError("TAPRepo sync state has an invalid format")
    articles = value["articles"]
    if not all(
        isinstance(article_id, str)
        and isinstance(digest, str)
        and len(digest) == 64
        and all(character in "0123456789abcdef" for character in digest)
        for article_id, digest in articles.items()
    ):
        raise ValueError("TAPRepo sync state has an invalid article entry")
    return articles


def _sync_endpoint(base_url: str) -> str:
    try:
        parts = urlsplit(base_url.strip())
        if (
            parts.scheme.lower() != "https"
            or not parts.hostname
            or parts.username is not None
            or parts.password is not None
            or parts.query
            or parts.fragment
        ):
            raise ValueError
    except ValueError as exc:
        raise ValueError("TAPREPO_BASE_URL must be an HTTPS origin without credentials or query data") from exc
    return urlunsplit(("https", parts.netloc, "/api/v1/vih/ingest/", "", ""))


def _push_batch(endpoint: str, token: str, batch: list[dict[str, str]]) -> dict[str, int]:
    body = json.dumps({"articles": batch}, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(body) > 2_400_000:
        raise ValueError("TAPRepo sync batch exceeds the request-size limit")
    for attempt in range(3):
        try:
            response = requests.post(
                endpoint,
                json={"articles": batch},
                headers={"X-VIH-Ingest-Token": token, "Accept": "application/json"},
                timeout=(5, 45),
                allow_redirects=False,
            )
        except requests.RequestException:
            if attempt < 2:
                time.sleep(2**attempt)
                continue
            raise ValueError("Could not reach TAPRepo during VIH sync")
        if response.status_code == 429 or response.status_code >= 500:
            if attempt < 2:
                retry_after = response.headers.get("Retry-After", "")
                try:
                    delay = min(max(int(retry_after), 1), 10)
                except ValueError:
                    delay = 2**attempt
                time.sleep(delay)
                continue
        if 300 <= response.status_code < 400:
            raise ValueError("TAPRepo redirected the VIH sync request; redirects are rejected")
        if response.status_code in {401, 403}:
            raise ValueError("TAPRepo rejected the VIH sync token; check the configured secrets")
        if response.status_code != 200:
            raise ValueError(f"TAPRepo rejected a VIH sync batch (HTTP {response.status_code})")
        try:
            result = response.json()
        except ValueError as exc:
            raise ValueError("TAPRepo returned an invalid VIH sync response") from exc
        if not isinstance(result, dict) or any(
            isinstance(result.get(key), bool) or not isinstance(result.get(key), int)
            for key in ("received", "inserted", "updated", "unchanged")
        ):
            raise ValueError("TAPRepo returned an invalid VIH sync response")
        return result
    raise ValueError("TAPRepo temporarily refused the VIH sync batch")


def sync(state_path: str) -> int:
    base_url = os.environ.get("TAPREPO_BASE_URL", "").strip()
    token = os.environ.get("TAPREPO_VIH_INGEST_TOKEN", "").strip()
    if len(token) < 32:
        raise ValueError("TAPREPO_VIH_INGEST_TOKEN must contain at least 32 characters")
    endpoint = _sync_endpoint(base_url)
    state_file = Path(state_path)
    prior = _load_sync_state(state_file)
    articles = _all_articles()
    pending: list[tuple[dict[str, str], str]] = []
    for article in articles:
        encoded = json.dumps(article, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        digest = hashlib.sha256(encoded).hexdigest()
        if prior.get(article["article_id"]) != digest:
            pending.append((article, digest))

    selected: list[tuple[dict[str, str], str]] = []
    selected_bytes = 0
    for item in pending:
        encoded_size = len(
            json.dumps(item[0], ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        )
        if len(selected) >= MAX_SYNC_BUNDLE_ARTICLES or selected_bytes + encoded_size > MAX_SYNC_BUNDLE_BYTES:
            break
        selected.append(item)
        selected_bytes += encoded_size

    inserted = updated = unchanged = batches = 0
    for start in range(0, len(selected), MAX_SYNC_BATCH_ARTICLES):
        batch_records = selected[start : start + MAX_SYNC_BATCH_ARTICLES]
        if sum(len(item[0]["text"].encode("utf-8")) for item in batch_records) > MAX_SYNC_BATCH_TEXT_BYTES:
            raise ValueError("TAPRepo sync batch exceeds the text-size limit")
        result = _push_batch(endpoint, token, [item[0] for item in batch_records])
        inserted += result["inserted"]
        updated += result["updated"]
        unchanged += result["unchanged"]
        batches += 1

    next_state = dict(prior)
    next_state.update({article["article_id"]: digest for article, digest in selected})
    _write_json(state_file, {"version": 1, "articles": next_state})
    github_output = os.environ.get("GITHUB_OUTPUT")
    if github_output:
        with Path(github_output).open("a", encoding="utf-8") as handle:
            handle.write("sync_state_ready=true\n")
            handle.write(f"sync_article_count={len(selected)}\n")
            handle.write(f"sync_articles_remaining={len(pending) - len(selected)}\n")
    print(
        "TAPRepo VIH sync completed: "
        f"{len(selected)} article(s), {batches} batch(es), "
        f"{inserted} inserted, {updated} updated, {unchanged} unchanged"
    )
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

    sync_command = commands.add_parser("sync", help="idempotently sync VIH rows to TAPRepo")
    sync_command.add_argument("--state", required=True, help="persistent local sync-state JSON path")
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
        if args.command == "sync":
            return sync(args.state)
    except (OSError, RAGError, ValueError) as exc:
        print(f"RAG feed export failed: {exc}")
        return 2
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
