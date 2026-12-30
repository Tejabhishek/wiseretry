"""Compare retry policies before shipping them."""

from wiseretry.sim import Scenario, compare

if __name__ == "__main__":
    results = compare(Scenario(clients=40, seed=0))
    for name, result in results.items():
        print(
            f"{name}: amplification={result.peak_amplification:.2f}x "
            f"success={result.success_rate:.0%}"
        )
