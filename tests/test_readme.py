from __future__ import annotations

from wiseretry import RetryBudget, deadline, retry, retry_call, time_remaining
from wiseretry.http import is_retryable_http_exception
from wiseretry.sim import Scenario, assert_amplification_below, simulate
from wiseretry.testing import fast_retries


def test_readme_quick_start_shape() -> None:
    @retry(on=(TimeoutError, ConnectionError), attempts=5, timeout=20.0, logger=False)
    def call_model(prompt: str) -> str:
        return prompt

    assert call_model("hello") == "hello"


def test_readme_llm_budget_and_deadline() -> None:
    model_budget = RetryBudget(ratio=0.1)

    @retry(
        on=(TimeoutError, ConnectionError),
        attempts=4,
        timeout=20.0,
        budget=model_budget,
        logger=False,
    )
    def complete(prompt: str) -> str:
        return prompt

    with deadline(8.0):
        assert complete("Summarize this support ticket") == (
            "Summarize this support ticket"
        )


def test_readme_budget_and_deadline() -> None:
    api_budget = RetryBudget(ratio=0.1)

    @retry(
        on=ConnectionError,
        attempts=4,
        timeout=10.0,
        budget=api_budget,
        logger=False,
    )
    def get_user(user_id: str) -> dict[str, str]:
        return {"id": user_id}

    with deadline(5.0):
        assert get_user("42") == {"id": "42"}
        remaining = time_remaining()
        assert remaining is not None
        assert remaining <= 5.0


def test_readme_retry_call_and_http_predicate() -> None:
    def fetch(url: str) -> str:
        return url

    assert retry_call(fetch, "https://example.test", on=TimeoutError, logger=False) == (
        "https://example.test"
    )
    assert is_retryable_http_exception(TimeoutError()) is True


def test_readme_simulator_and_fast_retries() -> None:
    result = simulate(Scenario(clients=8, duration=3, seed=1))
    assert result.total_calls > 0
    assert_amplification_below(result, bound=10.0)

    @retry(on=RuntimeError, attempts=2, timeout=5, logger=False, jitter="none", base=0)
    def work() -> str:
        return "ok"

    with fast_retries():
        assert work() == "ok"
