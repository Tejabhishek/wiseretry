"""Retry a flaky function until it succeeds."""

from wiseretry import retry
from wiseretry.testing import fast_retries

attempts = {"n": 0}


@retry(on=ConnectionError, attempts=4, timeout=5, logger=False, jitter="none", base=0)
def fetch_user() -> str:
    attempts["n"] += 1
    if attempts["n"] < 3:
        raise ConnectionError("temporary disconnect")
    return "ada"


if __name__ == "__main__":
    with fast_retries():
        print(fetch_user())
