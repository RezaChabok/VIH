import requests
from sqlalchemy.exc import SQLAlchemyError

from config import RAPIDAPI_KEY
from database import Tweet, get_session
from delivery import enabled, enqueue, telegram_enabled
from vih_rag.export_feed import tweet_article
from feed_control import FeedBudgetExceeded, FeedRunBudget
from feed_quota import ProviderBudget


class TwitterScraper:
    def __init__(self, request_budget: FeedRunBudget | ProviderBudget | None = None):
        self.api_url = "https://twitter-api45.p.rapidapi.com/search.php"
        self.request_budget = request_budget
        self.headers = {
            "X-RapidAPI-Key": RAPIDAPI_KEY,
            "X-RapidAPI-Host": "twitter-api45.p.rapidapi.com"
        }

    def fetch(self, keyword):
        timeout = self.request_budget.reserve_request() if self.request_budget else 15
        try:
            response = requests.get(
                self.api_url,
                headers=self.headers,
                params={"query": keyword},
                timeout=timeout,
                allow_redirects=False,
            )
            if isinstance(self.request_budget, ProviderBudget):
                self.request_budget.observe(response)
            response.raise_for_status()
            if 300 <= response.status_code < 400:
                print(f"Twitter API redirect rejected for '{keyword}'")
                return None
            return response.json()
        except requests.exceptions.RequestException as e:
            print(f"Twitter API error for '{keyword}': {e}")
            return None

    def process(self, keyword, bot):
        session = get_session()
        success = True
        try:
            data = self.fetch(keyword)
            if data is None:
                return False
            if isinstance(data, list) and not data:
                return True

            tweets = self._extract_tweets(data)
            if not tweets:
                if isinstance(data, dict) and self._has_explicit_empty_results(data):
                    print(f"No tweets extracted for '{keyword}'")
                    return True
                print(f"Unexpected Twitter response shape for '{keyword}'")
                return False

            for tweet in tweets:
                if self.request_budget:
                    self.request_budget.check_time()
                tweet_id = tweet.get('tweet_id')
                text = tweet.get('text')
                if not tweet_id or not text:
                    success = False
                    continue

                existing = session.query(Tweet).filter_by(id=tweet_id).first()
                if existing:
                    continue

                link = f"https://x.com/user/status/{tweet_id}"
                if self.request_budget:
                    self.request_budget.check_time()
                message = f"New Tweet:\n{text}\n{link}"
                if telegram_enabled():
                    queue_article = enabled()
                    article = tweet_article(tweet_id, text) if queue_article else None
                    if queue_article and article is None:
                        success = False
                        continue
                    enqueue(session, article, message, 1)
                elif not bot.send_message(message):
                    print(f"Telegram delivery failed for tweet {tweet_id}; will retry later")
                    success = False
                    continue

                session.add(Tweet(id=tweet_id, text=text))
                session.commit()
            return success
        except FeedBudgetExceeded:
            raise
        except SQLAlchemyError as e:
            print(f"Database error for keyword '{keyword}': {type(e).__name__}")
            session.rollback()
            return False
        except Exception as e:  # noqa: BLE001 - mark all unexpected source failures incomplete
            print(f"Unexpected error processing '{keyword}': {type(e).__name__}")
            session.rollback()
            return False
        finally:
            session.close()

    def _has_explicit_empty_results(self, data, depth=0):
        if depth > 5 or not isinstance(data, dict):
            return False
        for key in ("results", "tweets", "data", "timeline"):
            value = data.get(key)
            if isinstance(value, list):
                return not value
        return any(
            self._has_explicit_empty_results(value, depth + 1)
            for value in data.values()
            if isinstance(value, dict)
        )

    def _extract_tweets(self, data):

        tweets = []

        if isinstance(data, dict):
            for key in ('results', 'tweets', 'data', 'timeline'):
                items = data.get(key)
                if isinstance(items, list):
                    for item in items:
                        if isinstance(item, dict):
                            tid = item.get('tweet_id') or item.get('id') or item.get('id_str')
                            txt = item.get('text') or item.get('full_text') or item.get('content')
                            if tid and txt:
                                tweets.append({'tweet_id': str(tid), 'text': txt})

            if not tweets and 'tweet_id' in data:
                tid = data.get('tweet_id') or data.get('id')
                txt = data.get('text') or data.get('full_text')
                if tid and txt:
                    tweets.append({'tweet_id': str(tid), 'text': txt})

            if not tweets:
                tweets = self._search_tweets_recursive(data)

        elif isinstance(data, list):
            for item in data:
                if isinstance(item, dict):
                    tid = item.get('tweet_id') or item.get('id') or item.get('id_str')
                    txt = item.get('text') or item.get('full_text') or item.get('content')
                    if tid and txt:
                        tweets.append({'tweet_id': str(tid), 'text': txt})

        return tweets

    def _search_tweets_recursive(self, obj, depth=0):
        if depth > 5:
            return []

        results = []
        if isinstance(obj, dict):
            tid = obj.get('tweet_id') or obj.get('id') or obj.get('id_str')
            txt = obj.get('text') or obj.get('full_text')
            if tid and txt:
                results.append({'tweet_id': str(tid), 'text': txt})
            for value in obj.values():
                results.extend(self._search_tweets_recursive(value, depth + 1))
        elif isinstance(obj, list):
            for item in obj:
                results.extend(self._search_tweets_recursive(item, depth + 1))

        return results
