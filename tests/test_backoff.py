from __future__ import annotations

import random

import pytest

from wiseretry._backoff import backoff_cap, compute_backoff, retry_after_jitter


def test_backoff_cap_grows_then_stops_at_max_delay() -> None:
    assert backoff_cap(0, base=0.1, max_delay=8.0) == 0.1
    assert backoff_cap(1, base=0.1, max_delay=8.0) == 0.2
    assert backoff_cap(10, base=0.1, max_delay=8.0) == 8.0


def test_full_jitter_stays_inside_the_cap() -> None:
    rng = random.Random(0)
    delay = compute_backoff(3, base=0.5, max_delay=8.0, jitter="full", rng=rng)
    assert 0.0 <= delay <= 4.0


def test_no_jitter_returns_the_cap() -> None:
    assert compute_backoff(2, base=0.5, max_delay=8.0, jitter="none") == 2.0


def test_retry_after_jitter_never_goes_below_the_server_wait() -> None:
    rng = random.Random(1)
    waited = retry_after_jitter(2.0, rng=rng)
    assert waited >= 2.0
    assert waited <= 2.2


def test_backoff_rejects_negative_attempt() -> None:
    with pytest.raises(ValueError):
        backoff_cap(-1, base=0.1, max_delay=1.0)
