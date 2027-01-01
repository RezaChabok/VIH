"""Fail-closed policy and rate limiting for a future Telegram query adapter."""

from __future__ import annotations

import time
from collections import defaultdict, deque
from dataclasses import dataclass


class AssistantAccessDenied(PermissionError):
    pass


class AssistantRateLimited(RuntimeError):
    pass


@dataclass(frozen=True)
class AssistantRequest:
    user_id: int
    chat_id: int
    text: str


class AssistantPolicy:
    """Allow only explicitly configured identities and bounded query traffic."""

    def __init__(self, *, user_ids: set[int], chat_ids: set[int], max_requests: int = 10,
                 window_seconds: float = 900.0, clock=time.monotonic):
        if not user_ids or not chat_ids:
            raise ValueError("assistant allowlists must not be empty")
        if isinstance(max_requests, bool) or not isinstance(max_requests, int) or max_requests < 1:
            raise ValueError("max_requests must be positive")
        if window_seconds <= 0:
            raise ValueError("window_seconds must be positive")
        self.user_ids = frozenset(user_ids)
        self.chat_ids = frozenset(chat_ids)
        self.max_requests = max_requests
        self.window_seconds = float(window_seconds)
        self._clock = clock
        self._requests: defaultdict[tuple[int, int], deque[float]] = defaultdict(deque)

    def authorize(self, request: AssistantRequest) -> None:
        if request.user_id not in self.user_ids or request.chat_id not in self.chat_ids:
            raise AssistantAccessDenied("assistant request is not allowlisted")
        if not isinstance(request.text, str) or not request.text.strip() or len(request.text) > 512:
            raise AssistantAccessDenied("assistant query is invalid")
        now = self._clock()
        bucket = self._requests[(request.user_id, request.chat_id)]
        while bucket and bucket[0] <= now - self.window_seconds:
            bucket.popleft()
        if len(bucket) >= self.max_requests:
            raise AssistantRateLimited("assistant rate limit exceeded")
        bucket.append(now)

