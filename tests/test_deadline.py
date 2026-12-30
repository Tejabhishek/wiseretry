from __future__ import annotations

import pytest

from wiseretry import deadline, time_remaining
from wiseretry._deadline import resolve_deadline
from wiseretry.testing import fake_clock


def test_time_remaining_is_none_outside_a_deadline() -> None:
    assert time_remaining() is None


def test_deadline_reports_remaining_time() -> None:
    with deadline(1.0):
        remaining = time_remaining()
        assert remaining is not None
        assert 0.0 < remaining <= 1.0
    assert time_remaining() is None


def test_nested_deadline_only_shortens_the_budget() -> None:
    with deadline(5.0):
        outer = time_remaining()
        with deadline(0.2):
            inner = time_remaining()
            assert inner is not None and outer is not None
            assert inner <= outer
            assert inner <= 0.2
        restored = time_remaining()
        assert restored is not None
        assert restored > 0.2


@pytest.mark.asyncio
async def test_async_deadline_context() -> None:
    async with deadline(1.0):
        remaining = time_remaining()
        assert remaining is not None
        assert remaining <= 1.0


def test_resolve_deadline_uses_the_earliest_limit() -> None:
    with fake_clock() as clock:
        started = clock.monotonic()
        with deadline(1.0):
            resolved = resolve_deadline(timeout=10.0, started_at=started)
            ambient = time_remaining()
            assert resolved is not None and ambient is not None
            assert resolved == started + 1.0


def test_deadline_rejects_negative_seconds() -> None:
    with pytest.raises(ValueError):
        deadline(-1)
