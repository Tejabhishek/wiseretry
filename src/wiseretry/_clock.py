"""Monotonic clock used by retries, deadlines, and budgets."""

from __future__ import annotations

import asyncio
import time
from contextvars import ContextVar, Token


class Clock:
    """Real wall-clock implementation."""

    def monotonic(self) -> float:
        return time.monotonic()

    def sleep(self, seconds: float) -> None:
        time.sleep(max(0.0, seconds))

    async def async_sleep(self, seconds: float) -> None:
        await asyncio.sleep(max(0.0, seconds))


class FakeClock(Clock):
    """Deterministic clock for tests. Sleep advances virtual time."""

    def __init__(self, start: float = 0.0) -> None:
        self._now = start

    def monotonic(self) -> float:
        return self._now

    def advance(self, seconds: float) -> None:
        if seconds < 0:
            raise ValueError("cannot advance a clock backwards")
        self._now += seconds

    def sleep(self, seconds: float) -> None:
        self.advance(max(0.0, seconds))

    async def async_sleep(self, seconds: float) -> None:
        self.advance(max(0.0, seconds))
        # Yield so cancellation can still interrupt a retry wait.
        await asyncio.sleep(0)


_clock: ContextVar[Clock | None] = ContextVar("wiseretry_clock", default=None)
_REAL_CLOCK = Clock()


def current_clock() -> Clock:
    clock = _clock.get()
    if clock is None:
        return _REAL_CLOCK
    return clock


def set_clock(clock: Clock) -> Token[Clock | None]:
    return _clock.set(clock)


def reset_clock(token: Token[Clock | None]) -> None:
    _clock.reset(token)


def monotonic() -> float:
    return current_clock().monotonic()


def sleep(seconds: float) -> None:
    current_clock().sleep(seconds)


async def async_sleep(seconds: float) -> None:
    await current_clock().async_sleep(seconds)
