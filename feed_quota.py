"""Persist per-provider daily allowances across sequential feed runs."""

import json
import os
from datetime import date, datetime, timezone
from pathlib import Path

from feed_control import FeedBudgetExceeded, FeedRunBudget


class SourceLimited(FeedBudgetExceeded):
    """Only the current provider has to stop."""


class DailyQuota:
    def __init__(self, path: Path, today: date):
        self.path = path
        self.today = today
        self.state = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        if self.state.get("day") != today.isoformat():
            self.state = {
                "day": today.isoformat(),
                "sources": {},
                "cursors": self.state.get("cursors", {}),
            }

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(json.dumps(self.state), encoding="utf-8")
        temporary.replace(self.path)

    @classmethod
    def current(cls, path):
        return cls(path, datetime.now(timezone.utc).date())


class ProviderBudget:
    def __init__(self, shared: FeedRunBudget, quota: DailyQuota, name: str, monthly: int):
        self.shared = shared
        self.quota = quota
        self.name = name
        self.state = quota.state["sources"].setdefault(name, {"used": 0})
        # Any 31 consecutive UTC dates get at most one monthly allowance.
        # No reset timestamp or catch-up burst is needed after a missed run.
        day = quota.today.toordinal()
        self.limit = (day + 1) * monthly // 31 - day * monthly // 31
        resume = os.getenv(f"{name.upper()}_RESUME_ON")
        if resume and quota.today < date.fromisoformat(resume):
            self.limit = 0

    def reserve_request(self):
        if self.state.get("blocked") or self.state["used"] >= self.limit:
            raise SourceLimited("daily_limit")
        timeout = self.shared.reserve_request()
        self.state["used"] += 1
        self.quota.save()
        return timeout

    def observe(self, response):
        if response.status_code == 429:
            self.state["blocked"] = True
            self.quota.save()
            raise SourceLimited("http_429")
        if response.headers.get("X-RateLimit-Requests-Remaining") == "0":
            self.state["blocked"] = True
            self.quota.save()

    def check_time(self):
        self.shared.check_time()

    def sleep(self, seconds, sleep_fn):
        self.shared.sleep(seconds, sleep_fn)
