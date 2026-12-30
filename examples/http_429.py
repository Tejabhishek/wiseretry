"""Honor HTTP 429 Retry-After without depending on an HTTP client."""

from wiseretry import RetryState, retry
from wiseretry.http import TransientHTTPError, raise_for_transient
from wiseretry.testing import fast_retries


class Response:
    def __init__(self, status_code: int, headers: dict[str, str] | None = None) -> None:
        self.status_code = status_code
        self.headers = headers or {}
        self.body = "ok"


calls = {"n": 0}


def log_retry(state: RetryState) -> None:
    """Print the 429 and the server wait so a demo can show the retry."""
    retry_after = getattr(state.exception, "retry_after", None)
    wait = f", Retry-After {retry_after:g}s" if retry_after is not None else ""
    print(f"retry {state.attempt}: {state.exception}{wait}")


@retry(
    on=TransientHTTPError,
    attempts=3,
    timeout=5,
    logger=False,
    before_sleep=log_retry,
)
def get_resource() -> str:
    """Return a resource body after one simulated 429."""
    calls["n"] += 1
    if calls["n"] == 1:
        raise_for_transient(Response(429, {"Retry-After": "1"}))
    response = raise_for_transient(Response(200))
    assert isinstance(response, Response)
    return response.body


if __name__ == "__main__":
    with fast_retries():
        print(get_resource())
