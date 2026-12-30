"""Share one retry budget and deadline across model calls."""

from wiseretry import RetryBudget, deadline, retry
from wiseretry.testing import fast_retries

model_budget = RetryBudget(ratio=0.1)
calls = {"n": 0}


@retry(
    on=(TimeoutError, ConnectionError),
    attempts=4,
    timeout=10,
    budget=model_budget,
    logger=False,
    jitter="none",
    base=0,
)
def call_model(prompt: str) -> str:
    calls["n"] += 1
    if calls["n"] == 1:
        raise TimeoutError("upstream slow")
    return f"echo:{prompt}"


if __name__ == "__main__":
    with fast_retries(), deadline(5):
        print(call_model("hello"))
