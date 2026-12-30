"""Retry a flaky model call with a shared budget and request deadline."""

from wiseretry import RetryBudget, RetryState, deadline, retry
from wiseretry.testing import fast_retries

model_budget = RetryBudget(ratio=0.1)
calls = {"n": 0}


def log_retry(state: RetryState) -> None:
    """Print the failed attempt so a demo can show the retry."""
    print(f"retry {state.attempt}: {state.exception}")


@retry(
    on=(TimeoutError, ConnectionError),
    attempts=4,
    timeout=10,
    budget=model_budget,
    logger=False,
    jitter="none",
    base=0,
    before_sleep=log_retry,
)
def call_model(prompt: str) -> str:
    """Return a model-style completion after one simulated timeout."""
    calls["n"] += 1
    if calls["n"] == 1:
        raise TimeoutError("provider timeout")
    return f"echo:{prompt}"


if __name__ == "__main__":
    with fast_retries(), deadline(5):
        print(call_model("hello"))
