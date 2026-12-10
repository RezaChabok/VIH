"""Per-run request and wall-clock budgets for the existing feed pipeline."""

from __future__ import annotations

import time
from collections.abc import Callable

MAX_RAPIDAPI_REQUESTS_PER_RUN = 200
MAX_FEED_RUNTIME_SECONDS = 15 * 60
MAX_HTTP_REQUEST_TIMEOUT_SECONDS = 15


class FeedBudgetExceeded(RuntimeError):
    """The run must stop before exceeding its request or time budget."""

    def __init__(self, reason: str):
        self.reason = reason
        super().__init__(reason)


class FeedRunBudget:
    """Count RapidAPI calls and bound when new work can begin."""

    def __init__(
        self,
        *,
        max_requests: int = MAX_RAPIDAPI_REQUESTS_PER_RUN,
        max_runtime_seconds: float = MAX_FEED_RUNTIME_SECONDS,
        request_timeout_seconds: float = MAX_HTTP_REQUEST_TIMEOUT_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if isinstance(max_requests, bool) or not isinstance(max_requests, int) or max_requests < 1:
            raise ValueError("max_requests must be a positive integer")
        for value, name in (
            (max_runtime_seconds, "max_runtime_seconds"),
            (request_timeout_seconds, "request_timeout_seconds"),
        ):
            if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
                raise ValueError(f"{name} must be a positive number")
        self.max_requests = max_requests
        self.max_runtime_seconds = float(max_runtime_seconds)
        self.request_timeout_seconds = float(request_timeout_seconds)
        self._clock = clock
        self._started_at = clock()
        self.requests_used = 0

    @property
    def remaining_seconds(self) -> float:
        return max(0.0, self.max_runtime_seconds - (self._clock() - self._started_at))

    def check_time(self) -> None:
        if self.remaining_seconds <= 0:
            raise FeedBudgetExceeded("time_limit")

    def reserve_request(self) -> float:
        self.check_time()
        if self.requests_used >= self.max_requests:
            raise FeedBudgetExceeded("request_limit")
        self.requests_used += 1
        return min(self.request_timeout_seconds, self.remaining_seconds)

    def sleep(self, seconds: float, sleep_fn: Callable[[float], None] = time.sleep) -> None:
        self.check_time()
        delay = min(max(0.0, seconds), self.remaining_seconds)
        if delay:
            sleep_fn(delay)
        self.check_time()
