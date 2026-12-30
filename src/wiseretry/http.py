"""HTTP helpers that stay independent of requests, httpx, and urllib."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, cast

from wiseretry._retry_after import parse_retry_after

TRANSIENT_STATUSES = frozenset({408, 429, 500, 502, 503, 504})


class TransientHTTPError(Exception):
    """Raised when a response status is treated as retryable."""

    def __init__(self, response: object, message: str | None = None) -> None:
        self.response = response
        self.status_code = status_code_of(response)
        self.headers = headers_of(response)
        detail = message or f"transient HTTP status {self.status_code}"
        super().__init__(detail)

    @property
    def retry_after(self) -> float | None:
        if self.headers is None:
            return None
        return parse_retry_after(self.headers)


def status_code_of(response: object) -> int | None:
    """Read a status code from a duck-typed response object."""
    for attr in ("status_code", "status"):
        value = getattr(response, attr, None)
        if isinstance(value, int):
            return value
    return None


def headers_of(response: object) -> Mapping[str, Any] | None:
    """Read headers from a duck-typed response object."""
    headers = getattr(response, "headers", None)
    if headers is None:
        return None
    if isinstance(headers, Mapping) or hasattr(headers, "get"):
        return cast(Mapping[str, Any], headers)
    return None


def is_transient_status(status: int) -> bool:
    """Return True for statuses that are usually safe to retry."""
    return status in TRANSIENT_STATUSES


def is_transient_response(response: object) -> bool:
    """Return True when a response looks like a transient HTTP failure."""
    status = status_code_of(response)
    return status is not None and is_transient_status(status)


def retry_after_from_response(response: object) -> float | None:
    """Parse Retry-After from a duck-typed HTTP response."""
    headers = headers_of(response)
    if headers is None:
        return None
    return parse_retry_after(headers)


def raise_for_transient(response: object) -> object:
    """Raise :class:`TransientHTTPError` for retryable statuses.

    Non-transient responses are returned unchanged. Callers still decide
    whether a write is idempotent enough to retry.
    """
    if is_transient_response(response):
        raise TransientHTTPError(response)
    return response


def is_retryable_http_exception(exc: BaseException) -> bool:
    """Retry transport errors and transient HTTP status failures."""
    if isinstance(exc, (TimeoutError, ConnectionError, TransientHTTPError)):
        return True
    status = getattr(exc, "status_code", None)
    if isinstance(status, int) and is_transient_status(status):
        return True
    response = getattr(exc, "response", None)
    return response is not None and is_transient_response(response)
