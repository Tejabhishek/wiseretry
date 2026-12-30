from __future__ import annotations

import pytest

from wiseretry.__main__ import main
from wiseretry.sim import (
    Scenario,
    SimPolicy,
    assert_amplification_below,
    compare,
    simulate,
)


def test_simulator_is_deterministic_for_a_seed() -> None:
    scenario = Scenario(clients=8, error_rate=0.4, duration=3.0, seed=7)
    policy = SimPolicy(attempts=4, jitter="full")
    first = simulate(scenario, policy)
    second = simulate(scenario, policy)
    assert first == second
    assert first.total_attempts >= first.total_calls
    assert 0.0 <= first.success_rate <= 1.0


def test_compare_returns_three_policies() -> None:
    results = compare(Scenario(clients=6, duration=2.0, seed=1))
    assert set(results) == {"none", "full", "budget"}
    for result in results.values():
        assert result.peak_amplification >= 0


def test_assert_amplification_below_raises_when_exceeded() -> None:
    result = simulate(
        Scenario(
            clients=20,
            error_rate=1.0,
            duration=2.0,
            seed=0,
            request_interval=0.05,
        ),
        SimPolicy(attempts=5, jitter="none", base=0.01, max_delay=0.01),
    )
    with pytest.raises(AssertionError):
        assert_amplification_below(result, bound=0.1)


def test_cli_simulate_and_compare(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["simulate", "--clients", "4", "--duration", "1", "--seed", "1"]) == 0
    captured = capsys.readouterr()
    assert "amplification=" in captured.out or "peak load" in captured.out

    assert (
        main(
            [
                "simulate",
                "--compare",
                "--json",
                "--clients",
                "4",
                "--duration",
                "1",
            ]
        )
        == 0
    )
    captured = capsys.readouterr()
    assert '"none"' in captured.out
    assert '"budget"' in captured.out


def test_invalid_scenario_rejected() -> None:
    with pytest.raises(ValueError):
        simulate(Scenario(clients=0))
