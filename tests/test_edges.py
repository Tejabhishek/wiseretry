from __future__ import annotations

import asyncio
import logging
import subprocess
import sys
import time
from datetime import datetime

import pytest

from wiseretry import RetryBudget, deadline, retry, retry_call, retry_call_async
from wiseretry._backoff import backoff_cap, compute_backoff, retry_after_jitter
from wiseretry._deadline import resolve_deadline
from wiseretry._retry_after import (
    parse_http_date,
    parse_retry_after,
    parse_retry_after_value,
    retry_after_from_exception,
)
from wiseretry.http import (
    TransientHTTPError,
    headers_of,
    is_retryable_http_exception,
    is_transient_response,
    retry_after_from_response,
    status_code_of,
)
from wiseretry.sim import Scenario, SimPolicy, simulate
from wiseretry.testing import fast_retries


def test_policy_validation_errors() -> None:
    with pytest.raises(ValueError):
        retry(on=RuntimeError, timeout=-1)
    with pytest.raises(ValueError):
        retry(on=RuntimeError, base=-0.1)
    with pytest.raises(ValueError):
        retry(on=RuntimeError, max_delay=-1)
    with pytest.raises(ValueError):
        retry(on=RuntimeError, max_retry_after=-1)
    with pytest.raises(ValueError):
        retry(on=RuntimeError, jitter="sometimes")  # type: ignore[arg-type]


def test_backoff_validation_and_zero_cap() -> None:
    with pytest.raises(ValueError):
        backoff_cap(0, base=-1, max_delay=1)
    with pytest.raises(ValueError):
        backoff_cap(0, base=1, max_delay=-1)
    with pytest.raises(ValueError):
        compute_backoff(0, base=1, max_delay=1, jitter="sometimes")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        retry_after_jitter(-1)
    assert compute_backoff(0, base=0, max_delay=0, jitter="full") == 0.0
    assert retry_after_jitter(0.0) >= 0.0


def test_custom_logger_and_fn_kwargs() -> None:
    logger = logging.getLogger("wiseretry-test")

    def work(value: str) -> str:
        if value == "fail":
            raise RuntimeError("x")
        return value

    with fast_retries(), pytest.raises(RuntimeError):
        retry_call(
            work,
            "fail",
            on=RuntimeError,
            attempts=2,
            timeout=5,
            logger=logger,
            jitter="none",
            base=0,
        )
    assert (
        retry_call(
            work,
            on=RuntimeError,
            timeout=5,
            logger=None,
            fn_kwargs={"value": "ok"},
        )
        == "ok"
    )


def test_timeout_none_uses_only_ambient_deadline() -> None:
    assert resolve_deadline(timeout=None, started_at=time.monotonic()) is None

    @retry(
        on=RuntimeError,
        attempts=5,
        timeout=None,
        logger=False,
        jitter="none",
        base=1.0,
        max_delay=1.0,
    )
    def work() -> None:
        raise RuntimeError("slow")

    from wiseretry.testing import fake_clock

    with fake_clock(), deadline(0.05), pytest.raises(RuntimeError) as caught:
        work()
    assert any("deadline" in note for note in caught.value.__notes__)


def test_budget_prunes_old_entries() -> None:
    budget = RetryBudget(ratio=1.0, floor_per_second=0.0, window_seconds=0.05)
    budget.record_call()
    assert budget.allow_retry() is True
    time.sleep(0.06)
    calls, retries, _allowed = budget.snapshot()
    assert calls == 0
    assert retries == 0


def test_budget_rejects_negative_floor() -> None:
    with pytest.raises(ValueError):
        RetryBudget(floor_per_second=-1)


def test_retry_after_edge_headers_and_exceptions() -> None:
    assert parse_retry_after_value("   ") is None
    assert parse_retry_after_value("1.5") == 1.5
    naive = datetime(2015, 10, 21, 7, 28, 0)
    assert parse_retry_after_value("Wed, 21 Oct 2015 07:28:10 GMT", now=naive) == 10.0
    assert parse_http_date("not-a-date") is None

    class HeaderMap(dict[str, str]):
        def get(self, key: str, default: object = None) -> object:  # type: ignore[override]
            return None

    assert parse_retry_after(HeaderMap({"Retry-After": "6"})) == 6.0

    class HeaderError(Exception):
        def __init__(self) -> None:
            self.headers = {"Retry-After": "4"}

    class EmptyResponseError(Exception):
        def __init__(self) -> None:
            self.response = object()

    assert retry_after_from_exception(HeaderError()) == 4.0
    assert retry_after_from_exception(EmptyResponseError()) is None
    assert retry_after_from_exception(RuntimeError("x")) is None


def test_http_helpers_cover_status_attr_and_missing_headers() -> None:
    class StatusOnly:
        status = 503

    class NoHeaders:
        status_code = 429

    class WeirdHeaders:
        status_code = 200
        headers = "nope"

    class StatusError(Exception):
        status_code = 502

    assert status_code_of(StatusOnly()) == 503
    assert status_code_of(object()) is None
    assert headers_of(NoHeaders()) is None
    assert headers_of(WeirdHeaders()) is None
    assert is_transient_response(object()) is False
    assert retry_after_from_response(NoHeaders()) is None
    error = TransientHTTPError(NoHeaders())
    assert error.retry_after is None
    assert is_retryable_http_exception(StatusError()) is True
    assert is_retryable_http_exception(TransientHTTPError(NoHeaders())) is True


@pytest.mark.asyncio
async def test_async_result_retry_and_fatal_errors() -> None:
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
    async def work() -> str:
        calls["n"] += 1
        return "again"

    with fast_retries():
        assert await work() == "again"
    assert calls["n"] == 3

    @retry(on=Exception, attempts=3, timeout=5, logger=False)
    async def boom() -> None:
        raise SystemExit

    with pytest.raises(SystemExit):
        await boom()

    @retry(on=Exception, attempts=3, timeout=5, logger=False)
    async def cancelled() -> None:
        raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        await cancelled()


@pytest.mark.asyncio
async def test_retry_call_async_fn_kwargs() -> None:
    async def work(value: str) -> str:
        return value

    result = await retry_call_async(
        work,
        on=RuntimeError,
        timeout=5,
        logger=False,
        fn_kwargs={"value": "ok"},
    )
    assert result == "ok"


def test_simulator_validation_and_spike_error_rate() -> None:
    with pytest.raises(ValueError):
        simulate(Scenario(error_rate=1.5))
    with pytest.raises(ValueError):
        simulate(Scenario(duration=0))
    with pytest.raises(ValueError):
        simulate(policy=SimPolicy(attempts=0))
    result = simulate(
        Scenario(
            clients=4,
            error_rate=0.1,
            spike_error_rate=0.8,
            duration=2.0,
            seed=3,
        ),
        SimPolicy(attempts=3, budget_ratio=0.2),
    )
    assert result.total_calls > 0


def test_cli_compare_text_and_json(capsys: pytest.CaptureFixture[str]) -> None:
    from wiseretry.__main__ import main

    assert main(["simulate", "--compare", "--clients", "3", "--duration", "1"]) == 0
    captured = capsys.readouterr()
    assert "no jitter" in captured.out
    assert main(["simulate", "--json", "--clients", "3", "--duration", "1"]) == 0
    captured = capsys.readouterr()
    assert '"peak_amplification"' in captured.out


def test_module_main_help() -> None:
    completed = subprocess.run(
        [sys.executable, "-m", "wiseretry", "--help"],
        check=False,
        capture_output=True,
        text=True,
    )
    assert completed.returncode == 0
    assert "simulate" in completed.stdout
