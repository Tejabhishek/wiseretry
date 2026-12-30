from __future__ import annotations

import pytest

from wiseretry import RetryBudget


def test_budget_allows_retries_under_the_floor() -> None:
    budget = RetryBudget(ratio=0.1, floor_per_second=1.0, window_seconds=10.0)
    budget.record_call()
    assert budget.allow_retry() is True


def test_budget_exhausts_when_retries_exceed_ratio_and_floor() -> None:
    budget = RetryBudget(ratio=0.0, floor_per_second=0.0, window_seconds=10.0)
    budget.record_call()
    assert budget.allow_retry() is False


def test_budget_ratio_scales_with_recorded_calls() -> None:
    budget = RetryBudget(ratio=0.5, floor_per_second=0.0, window_seconds=10.0)
    for _ in range(4):
        budget.record_call()
    assert budget.allow_retry() is True
    assert budget.allow_retry() is True
    assert budget.allow_retry() is False
    calls, retries, allowed = budget.snapshot()
    assert calls == 4
    assert retries == 2
    assert allowed == 2.0


def test_budget_rejects_invalid_config() -> None:
    with pytest.raises(ValueError):
        RetryBudget(ratio=-0.1)
    with pytest.raises(ValueError):
        RetryBudget(window_seconds=0)
