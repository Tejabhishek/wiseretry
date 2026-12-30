"""Honor HTTP 429 Retry-After without depending on an HTTP client."""

from wiseretry import retry
from wiseretry.http import TransientHTTPError, raise_for_transient
from wiseretry.testing import fast_retries


class Response:
    def __init__(self, status_code: int, headers: dict[str, str] | None = None) -> None:
        self.status_code = status_code
        self.headers = headers or {}
        self.body = "ok"


calls = {"n": 0}


@retry(on=TransientHTTPError, attempts=3, timeout=5, logger=False)
def get_resource() -> str:
    calls["n"] += 1
    if calls["n"] == 1:
        raise_for_transient(Response(429, {"Retry-After": "1"}))
    response = raise_for_transient(Response(200))
    assert isinstance(response, Response)
    return response.body


if __name__ == "__main__":
    with fast_retries():
        print(get_resource())
