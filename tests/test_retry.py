from __future__ import annotations

import asyncio
import random

import pytest

from wiseretry import RetryBudget, deadline, retry, retry_call, retry_call_async
from wiseretry.testing import fake_clock, fast_retries


def test_success_on_first_try() -> None:
    calls = {"n": 0}

    @retry(on=RuntimeError, attempts=3, timeout=5, logger=False)
    def work() -> str:
        calls["n"] += 1
        return "ok"

    assert work() == "ok"
    assert calls["n"] == 1


def test_retries_until_success() -> None:
    calls = {"n": 0}

    @retry(on=RuntimeError, attempts=4, timeout=5, logger=False, jitter="none", base=0)
    def work() -> str:
        calls["n"] += 1
        if calls["n"] < 3:
            raise RuntimeError("flaky")
        return "ok"

    with fast_retries():
        assert work() == "ok"
    assert calls["n"] == 3


def test_reraises_original_exception_after_attempts() -> None:
    @retry(on=ValueError, attempts=2, timeout=5, logger=False, jitter="none", base=0)
    def work() -> None:
        raise ValueError("nope")

    with fast_retries(), pytest.raises(ValueError, match="nope") as caught:
        work()
    assert any("attempts" in note for note in caught.value.__notes__)


def test_does_not_retry_unnamed_exceptions() -> None:
    @retry(on=ValueError, attempts=3, timeout=5, logger=False)
    def work() -> None:
        raise TypeError("wrong type")

    with pytest.raises(TypeError, match="wrong type") as caught:
        work()
    assert any("non_retryable" in note for note in caught.value.__notes__)


def test_giveup_stops_immediately() -> None:
    calls = {"n": 0}

    @retry(
        on=RuntimeError,
        attempts=5,
        timeout=5,
        logger=False,
        giveup=lambda exc: "fatal" in str(exc),
    )
    def work() -> None:
        calls["n"] += 1
        raise RuntimeError("fatal")

    with pytest.raises(RuntimeError):
        work()
    assert calls["n"] == 1


def test_retry_if_result_returns_last_result_when_exhausted() -> None:
    calls = {"n": 0}

    @retry(
        on=RuntimeError,
        attempts=3,
        timeout=5,
        logger=False,
        jitter="none",
        base=0,
        retry_if_result=lambda value: value == "again",
    )
    def work() -> str:
        calls["n"] += 1
        return "again"

    with fast_retries():
        assert work() == "again"
    assert calls["n"] == 3


def test_timeout_stops_before_sleeping_past_deadline() -> None:
    @retry(
        on=RuntimeError,
        attempts=10,
        timeout=0.05,
        logger=False,
        jitter="none",
        base=1.0,
        max_delay=1.0,
    )
    def work() -> None:
        raise RuntimeError("slow")

    with fake_clock(), pytest.raises(RuntimeError) as caught:
        work()
    assert any("timeout" in note for note in caught.value.__notes__)


def test_retry_after_longer_than_timeout_fails_immediately() -> None:
    class HintedError(RuntimeError):
        retry_after = 30

    slept = {"n": 0}

    @retry(
        on=HintedError,
        attempts=5,
        timeout=1.0,
        logger=False,
        jitter="none",
        base=0.1,
        before_sleep=lambda state: slept.__setitem__("n", slept["n"] + 1),
    )
    def work() -> None:
        raise HintedError("429")

    with fake_clock() as clock, pytest.raises(HintedError) as caught:
        work()
    assert slept["n"] == 0
    assert clock.monotonic() == 0.0
    assert any("timeout" in note for note in caught.value.__notes__)


def test_ambient_deadline_stops_retries() -> None:
    @retry(
        on=RuntimeError,
        attempts=10,
        timeout=30,
        logger=False,
        jitter="none",
        base=1.0,
        max_delay=1.0,
    )
    def work() -> None:
        raise RuntimeError("slow")

    with fake_clock(), deadline(0.05), pytest.raises(RuntimeError) as caught:
        work()
    assert any("deadline" in note for note in caught.value.__notes__)


def test_budget_exhaustion_stops_retries() -> None:
    budget = RetryBudget(ratio=0.0, floor_per_second=0.0, window_seconds=10.0)

    @retry(
        on=RuntimeError,
        attempts=5,
        timeout=5,
        logger=False,
        jitter="none",
        base=0,
        budget=budget,
    )
    def work() -> None:
        raise RuntimeError("down")

    with fast_retries(), pytest.raises(RuntimeError) as caught:
        work()
    assert any("budget" in note for note in caught.value.__notes__)


def test_retry_after_is_honored_as_a_floor() -> None:
    waits: list[float] = []

    class HintedError(RuntimeError):
        retry_after = 1.5

    @retry(
        on=HintedError,
        attempts=2,
        timeout=5,
        logger=False,
        jitter="none",
        base=0.1,
        before_sleep=lambda state: waits.append(state.wait),
        rng=random.Random(0),
    )
    def work() -> None:
        raise HintedError("429")

    with fast_retries(), pytest.raises(HintedError):
        work()
    assert waits
    assert waits[0] >= 1.5


def test_retry_call_uses_runtime_config() -> None:
    calls = {"n": 0}

    def work() -> str:
        calls["n"] += 1
        if calls["n"] < 2:
            raise RuntimeError("flaky")
        return "ok"

    with fast_retries():
        result = retry_call(
            work,
            on=RuntimeError,
            attempts=3,
            timeout=5,
            logger=False,
            jitter="none",
            base=0,
        )
    assert result == "ok"


def test_predicate_on_controls_retry() -> None:
    calls = {"n": 0}

    @retry(
        on=lambda exc: isinstance(exc, RuntimeError) and "retry" in str(exc),
        attempts=3,
        timeout=5,
        logger=False,
        jitter="none",
        base=0,
    )
    def work() -> str:
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("retry me")
        return "ok"

    with fast_retries():
        assert work() == "ok"
    assert calls["n"] == 2


def test_keyboard_interrupt_is_not_retried() -> None:
    calls = {"n": 0}

    @retry(on=Exception, attempts=3, timeout=5, logger=False)
    def work() -> None:
        calls["n"] += 1
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        work()
    assert calls["n"] == 1


@pytest.mark.asyncio
async def test_async_retry_matches_sync_behavior() -> None:
    calls = {"n": 0}

    @retry(on=RuntimeError, attempts=3, timeout=5, logger=False, jitter="none", base=0)
    async def work() -> str:
        calls["n"] += 1
        if calls["n"] < 2:
            raise RuntimeError("flaky")
        return "ok"

    with fast_retries():
        assert await work() == "ok"
    assert calls["n"] == 2


@pytest.mark.asyncio
async def test_async_cancellation_during_sleep_propagates() -> None:
    started = asyncio.Event()

    @retry(
        on=RuntimeError,
        attempts=5,
        timeout=30,
        logger=False,
        jitter="none",
        base=10,
        max_delay=10,
    )
    async def work() -> None:
        started.set()
        raise RuntimeError("fail")

    task = asyncio.create_task(work())
    await started.wait()
    await asyncio.sleep(0.01)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


@pytest.mark.asyncio
async def test_retry_call_async() -> None:
    calls = {"n": 0}

    async def work() -> str:
        calls["n"] += 1
        if calls["n"] < 2:
            raise RuntimeError("flaky")
        return "ok"

    with fast_retries():
        result = await retry_call_async(
            work,
            on=RuntimeError,
            attempts=3,
            timeout=5,
            logger=False,
            jitter="none",
            base=0,
        )
    assert result == "ok"


def test_before_sleep_receives_state() -> None:
    seen: list[int] = []

    @retry(
        on=RuntimeError,
        attempts=2,
        timeout=5,
        logger=False,
        jitter="none",
        base=0,
        before_sleep=lambda state: seen.append(state.attempt),
    )
    def work() -> None:
        raise RuntimeError("x")

    with fast_retries(), pytest.raises(RuntimeError):
        work()
    assert seen == [1]


def test_invalid_attempts_rejected() -> None:
    with pytest.raises(ValueError):
        retry(on=RuntimeError, attempts=0)
