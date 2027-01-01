import hashlib
from html.parser import HTMLParser
import os
import sys
import time

import requests
from sqlalchemy.exc import SQLAlchemyError

from config import RAPIDAPI_KEY_MEDIUM
from database import Post, get_session
from delivery import enabled, enqueue, telegram_enabled
from vih_rag.export_feed import medium_article
from feed_control import FeedBudgetExceeded, FeedRunBudget
from feed_quota import ProviderBudget
from url_identity import canonicalize_medium_url
from safe_fetch import UnsafeFetchError, fetch_bounded_text


MAX_STORED_ARTICLE_BYTES = 256 * 1024


class _TextExtractor(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)


def _strip_html(value):
    parser = _TextExtractor()
    parser.feed(value)
    parser.close()
    return " ".join("".join(parser.parts).split())


def _article_content(post):
    """Extract bounded text only from fields returned by the configured API."""
    for field in ("content", "body", "text", "description", "summary"):
        value = post.get(field)
        if not isinstance(value, str) or not value.strip():
            continue
        content = _strip_html(value)
        if not content:
            continue
        encoded = content.encode("utf-8")
        if len(encoded) > MAX_STORED_ARTICLE_BYTES:
            marker = "\n[Medium content truncated by VIH]"
            budget = MAX_STORED_ARTICLE_BYTES - len(marker.encode("utf-8"))
            content = encoded[:budget].decode("utf-8", errors="ignore").rstrip() + marker
        return content
    return ""


def _article_published_at(post):
    """Keep provider publication metadata as an opaque, bounded value."""
    for field in ("published_at", "publishedAt", "publication_date", "date"):
        value = post.get(field)
        if isinstance(value, (str, int, float)):
            value = str(value).strip()
            if value and len(value) <= 64:
                return value
    return None


def _content_digest(content):
    return hashlib.sha256(content.encode("utf-8")).hexdigest() if content else None


def _optional_article_fetch(link, *, max_fetches, fetches_used):
    if os.getenv("VIH_ENABLE_ARTICLE_FETCH") != "1" or fetches_used >= max_fetches:
        return ""
    try:
        html = fetch_bounded_text(link)
    except UnsafeFetchError as exc:
        print(f"Article extraction rejected: {type(exc).__name__}", file=sys.stderr)
        return ""
    return _article_content({"content": html})


class MediumScraper:
    def __init__(self, request_budget: FeedRunBudget | ProviderBudget | None = None):
        self.base_url = "https://medium2.p.rapidapi.com"
        self.request_budget = request_budget
        self._stored_link_by_canonical: dict[str, str] | None = None
        try:
            self.max_article_fetches = min(2, max(0, int(os.getenv("VIH_ARTICLE_FETCH_MAX_PER_RUN", "2"))))
        except ValueError:
            self.max_article_fetches = 2
        self._article_fetches = 0
        self.headers = {
            "x-rapidapi-key": RAPIDAPI_KEY_MEDIUM,
            "x-rapidapi-host": "medium2.p.rapidapi.com"
        }

    def fetch_and_process(self, keyword, bot):
        session = get_session()
        success = True
        try:
            article_ids = self._search_articles(keyword)
            if article_ids is None or not isinstance(article_ids, list):
                return False
            if not article_ids:
                print(f"No articles found for '{keyword}'", file=sys.stderr)
                return True

            for article_id in article_ids[:5]:
                post = self._get_article_info(article_id)
                if self.request_budget:
                    self.request_budget.check_time()
                if post is None:
                    success = False
                    continue

                raw_title = post.get("title")
                title = raw_title.strip() if isinstance(raw_title, str) else ""
                raw_link = post.get("url")
                link = canonicalize_medium_url(raw_link) if isinstance(raw_link, str) else None
                if not title or not link:
                    success = False
                    continue
                content = _article_content(post)
                if not content:
                    fetched = _optional_article_fetch(
                        link,
                        max_fetches=self.max_article_fetches,
                        fetches_used=self._article_fetches,
                    )
                    if fetched:
                        self._article_fetches += 1
                        content = fetched
                published_at = _article_published_at(post)
                content_sha256 = _content_digest(content)

                try:
                    if self._stored_link_by_canonical is None:
                        self._stored_link_by_canonical = {}
                        stored_links = session.query(Post.link).all()
                        for (stored_link,) in stored_links:
                            canonical = canonicalize_medium_url(stored_link)
                            if canonical is not None:
                                self._stored_link_by_canonical.setdefault(canonical, stored_link)

                    stored_link = self._stored_link_by_canonical.get(link)
                    stored_post = (
                        session.query(Post).filter_by(link=stored_link).one_or_none()
                        if stored_link is not None
                        else None
                    )
                    if stored_post is None:
                        if self.request_budget:
                            self.request_budget.check_time()
                        message = f"{title}\n{link}"
                        queued = telegram_enabled()
                        if queued:
                            article = medium_article(link, title, content) if enabled() else None
                            enqueue(session, article, message, 2)
                        if not queued and not bot.send_message(message, bot_number=2):
                            print(f"Telegram delivery failed for '{title}'; will retry later", file=sys.stderr)
                            success = False
                        else:
                            session.add(Post(
                                link=link,
                                title=title,
                                content=content or None,
                                source="Medium",
                                published_at=published_at,
                                content_sha256=content_sha256,
                            ))
                            session.commit()
                            self._stored_link_by_canonical[link] = link
                    else:
                        changed = False
                        if stored_post.title != title:
                            stored_post.title = title
                            changed = True
                        if content and stored_post.content != content:
                            stored_post.content = content
                            changed = True
                        if stored_post.source != "Medium":
                            stored_post.source = "Medium"
                            changed = True
                        if published_at and stored_post.published_at != published_at:
                            stored_post.published_at = published_at
                            changed = True
                        if content_sha256 and stored_post.content_sha256 != content_sha256:
                            stored_post.content_sha256 = content_sha256
                            changed = True
                        if changed:
                            if enabled():
                                enqueue(session, medium_article(link, title, stored_post.content), None, 2)
                            session.commit()
                except SQLAlchemyError as exc:
                    print(f"DB error for '{title}': {type(exc).__name__}", file=sys.stderr)
                    session.rollback()
                    success = False

                if self.request_budget:
                    self.request_budget.sleep(1, time.sleep)
                else:
                    time.sleep(1)

            return success
        except FeedBudgetExceeded:
            raise
        except SQLAlchemyError as exc:
            print(f"DB error for '{keyword}': {type(exc).__name__}", file=sys.stderr)
            session.rollback()
            return False
        except Exception as exc:  # noqa: BLE001 - mark all unexpected source failures incomplete
            print(f"Medium processing error for '{keyword}': {type(exc).__name__}", file=sys.stderr)
            session.rollback()
            return False
        finally:
            session.close()

    def _search_articles(self, query):
        timeout = self.request_budget.reserve_request() if self.request_budget else 15
        try:
            resp = requests.get(
                f"{self.base_url}/search/articles",
                headers=self.headers,
                params={"query": query},
                timeout=timeout,
                allow_redirects=False,
            )
            if isinstance(self.request_budget, ProviderBudget):
                self.request_budget.observe(resp)
            resp.raise_for_status()
            if 300 <= resp.status_code < 400:
                print(f"Search redirect rejected for '{query}'", file=sys.stderr)
                return None
            data = resp.json()

            if isinstance(data, dict) and isinstance(data.get("articles"), list):
                return data["articles"]
            if isinstance(data, list):
                return data
            print(f"Unexpected search response shape for '{query}'", file=sys.stderr)
            return None
        except FeedBudgetExceeded:
            raise
        except (requests.RequestException, ValueError, TypeError, AttributeError) as exc:
            print(f"Search error for '{query}': {type(exc).__name__}", file=sys.stderr)
            return None

    def _get_article_info(self, article_id):
        timeout = self.request_budget.reserve_request() if self.request_budget else 15
        try:
            resp = requests.get(
                f"{self.base_url}/article/{article_id}",
                headers=self.headers,
                timeout=timeout,
                allow_redirects=False,
            )
            if isinstance(self.request_budget, ProviderBudget):
                self.request_budget.observe(resp)
            resp.raise_for_status()
            if 300 <= resp.status_code < 400:
                print(f"Article info redirect rejected for {article_id}", file=sys.stderr)
                return None
            data = resp.json()
            return data if isinstance(data, dict) else None
        except FeedBudgetExceeded:
            raise
        except (requests.RequestException, ValueError, TypeError, AttributeError) as exc:
            print(f"Article info error for {article_id}: {type(exc).__name__}", file=sys.stderr)
            return None
