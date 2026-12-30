"""Command-line interface for wiseretry."""

from __future__ import annotations

import argparse
import json
from collections.abc import Sequence

from wiseretry.sim import Scenario, SimPolicy, SimResult, compare, simulate


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="wiseretry",
        description="Budget-aware retries: simulate retry storms before you ship.",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sim = sub.add_parser("simulate", help="Run the retry-storm simulator")
    sim.add_argument("--clients", type=int, default=40)
    sim.add_argument("--error-rate", type=float, default=0.05)
    sim.add_argument("--duration", type=float, default=12.0)
    sim.add_argument("--attempts", type=int, default=5)
    sim.add_argument("--timeout", type=float, default=20.0)
    sim.add_argument("--base", type=float, default=0.1)
    sim.add_argument("--max-delay", type=float, default=8.0)
    sim.add_argument("--jitter", choices=("full", "none"), default="full")
    sim.add_argument("--budget", type=float, default=None)
    sim.add_argument("--seed", type=int, default=0)
    sim.add_argument("--compare", action="store_true")
    sim.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    scenario = Scenario(
        clients=args.clients,
        error_rate=args.error_rate,
        duration=args.duration,
        seed=args.seed,
    )
    policy = SimPolicy(
        attempts=args.attempts,
        timeout=args.timeout,
        base=args.base,
        max_delay=args.max_delay,
        jitter=args.jitter,
        budget_ratio=args.budget,
    )

    if args.compare:
        results = compare(scenario, policy)
        payload = {name: _result_dict(result) for name, result in results.items()}
        if args.json:
            print(json.dumps(payload, indent=2))
        else:
            print(_format_compare(results))
        return 0

    result = simulate(scenario, policy)
    if args.json:
        print(json.dumps(_result_dict(result), indent=2))
    else:
        print(_format_result("custom", result))
    return 0


def _result_dict(result: SimResult) -> dict[str, float | int | str]:
    return {
        "policy": result.policy_name,
        "peak_amplification": round(result.peak_amplification, 3),
        "p99_latency": round(result.p99_latency, 3),
        "success_rate": round(result.success_rate, 3),
        "total_attempts": result.total_attempts,
        "total_calls": result.total_calls,
        "successful_calls": result.successful_calls,
    }


def _format_result(name: str, result: SimResult) -> str:
    return (
        f"{name}: amplification={result.peak_amplification:.2f}x "
        f"p99={result.p99_latency:.3f}s "
        f"success={result.success_rate:.1%} "
        f"attempts={result.total_attempts} "
        f"calls={result.total_calls}"
    )


def _format_compare(results: dict[str, SimResult]) -> str:
    labels = {
        "none": "no jitter",
        "full": "full jitter",
        "budget": "full jitter+budget",
    }
    header = f"{'policy':<20} {'peak load':>10} {'attempts':>9} {'success':>8}"
    lines = [header]
    for name, result in results.items():
        label = labels.get(name, name)
        lines.append(
            f"{label:<20} {result.peak_amplification:>9.2f}x "
            f"{result.total_attempts:>9} {result.success_rate:>7.1%}"
        )
    return "\n".join(lines)


if __name__ == "__main__":
    raise SystemExit(main())
