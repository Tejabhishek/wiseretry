from __future__ import annotations

import pytest

from wiseretry.http import (
    TransientHTTPError,
    is_retryable_http_exception,
    is_transient_response,
    raise_for_transient,
    retry_after_from_response,
)


class Response:
    def __init__(self, status_code: int, headers: dict[str, str] | None = None) -> None:
        self.status_code = status_code
        self.headers = headers or {}


def test_transient_statuses() -> None:
    assert is_transient_response(Response(429)) is True
    assert is_transient_response(Response(503)) is True
    assert is_transient_response(Response(404)) is False
    assert is_transient_response(Response(200)) is False


def test_raise_for_transient() -> None:
    response = Response(429, {"Retry-After": "2"})
    with pytest.raises(TransientHTTPError) as caught:
        raise_for_transient(response)
    assert caught.value.status_code == 429
    assert caught.value.retry_after == 2.0
    assert raise_for_transient(Response(200)) is not None


def test_retry_after_from_response() -> None:
    assert retry_after_from_response(Response(429, {"Retry-After": "5"})) == 5.0


def test_retryable_http_exception_detects_status_errors() -> None:
    class StatusError(Exception):
        def __init__(self) -> None:
            self.response = Response(503)

    assert is_retryable_http_exception(StatusError()) is True
    assert is_retryable_http_exception(ValueError("no")) is False
    assert is_retryable_http_exception(TimeoutError()) is True
