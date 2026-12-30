"""Process-wide retry budget that caps extra traffic during an outage."""

from __future__ import annotations

import threading
from collections import deque

from wiseretry._clock import monotonic


class RetryBudget:
    """Allow retries only while they stay a fraction of recent real traffic.

    Each first attempt records a call. Each retry consumes budget. A small
    floor keeps low-QPS clients from being unable to retry at all. Share one
    budget per downstream dependency.
    """

    def __init__(
        self,
        ratio: float = 0.1,
        *,
        floor_per_second: float = 1.0,
        window_seconds: float = 10.0,
    ) -> None:
        if ratio < 0:
            raise ValueError("ratio must be >= 0")
        if floor_per_second < 0:
            raise ValueError("floor_per_second must be >= 0")
        if window_seconds <= 0:
            raise ValueError("window_seconds must be > 0")
        self.ratio = ratio
        self.floor_per_second = floor_per_second
        self.window_seconds = window_seconds
        self._lock = threading.Lock()
        self._calls: deque[float] = deque()
        self._retries: deque[float] = deque()

    def record_call(self) -> None:
        """Record one original call. Retries must not call this."""
        now = monotonic()
        with self._lock:
            self._prune(now)
            self._calls.append(now)

    def allow_retry(self) -> bool:
        """Return True and consume budget if another retry is allowed."""
        now = monotonic()
        with self._lock:
            self._prune(now)
            allowed = max(
                self.ratio * len(self._calls),
                self.floor_per_second * self.window_seconds,
            )
            if len(self._retries) + 1 > allowed:
                return False
            self._retries.append(now)
            return True

    def snapshot(self) -> tuple[int, int, float]:
        """Return ``(calls, retries, allowed_retries)`` in the current window."""
        now = monotonic()
        with self._lock:
            self._prune(now)
            allowed = max(
                self.ratio * len(self._calls),
                self.floor_per_second * self.window_seconds,
            )
            return len(self._calls), len(self._retries), allowed

    def _prune(self, now: float) -> None:
        cutoff = now - self.window_seconds
        while self._calls and self._calls[0] < cutoff:
            self._calls.popleft()
        while self._retries and self._retries[0] < cutoff:
            self._retries.popleft()
