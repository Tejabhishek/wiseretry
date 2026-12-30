"""Helpers that make retry tests fast and deterministic."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from wiseretry._clock import FakeClock, reset_clock, set_clock

_fast_retries: ContextVar[bool] = ContextVar("wiseretry_fast_retries", default=False)


def fast_retries_enabled() -> bool:
    """Return True when sleeps should be skipped."""
    return _fast_retries.get()


@contextmanager
def fast_retries() -> Iterator[None]:
    """Skip retry sleeps in the current context.

    Use this in unit tests so backoff does not slow the suite. Deadlines
    still follow the active clock. Pair this with ``fake_clock()`` when a
    test uses a tight timeout.
    """
    token = _fast_retries.set(True)
    try:
        yield
    finally:
        _fast_retries.reset(token)


@contextmanager
def fake_clock(start: float = 0.0) -> Iterator[FakeClock]:
    """Replace the retry clock with a deterministic virtual clock.

    Sleeps advance virtual time instead of waiting. Use this for timeout
    and deadline tests so a slow CI runner cannot expire a razor-thin
    real-time budget.
    """
    clock = FakeClock(start)
    token = set_clock(clock)
    try:
        yield clock
    finally:
        reset_clock(token)
