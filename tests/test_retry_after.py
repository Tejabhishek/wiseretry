from __future__ import annotations

from datetime import UTC, datetime, timedelta

from wiseretry._retry_after import (
    parse_http_date,
    parse_retry_after,
    parse_retry_after_value,
    retry_after_from_exception,
)


def test_parse_delay_seconds() -> None:
    assert parse_retry_after("12") == 12.0
    assert parse_retry_after({"Retry-After": "3"}) == 3.0


def test_parse_imf_fixdate_with_date_header_ignores_client_clock() -> None:
    headers = {
        "Retry-After": "Wed, 21 Oct 2015 07:28:30 GMT",
        "Date": "Wed, 21 Oct 2015 07:28:00 GMT",
    }
    skewed_now = datetime(1999, 1, 1, tzinfo=UTC)
    assert parse_retry_after(headers, now=skewed_now) == 30.0


def test_parse_rfc850_and_asctime_dates() -> None:
    rfc850 = parse_http_date("Sunday, 06-Nov-94 08:49:37 GMT")
    asctime = parse_http_date("Sun Nov  6 08:49:37 1994")
    assert rfc850 is not None
    assert asctime is not None
    assert rfc850.year == 1994
    assert asctime.year == 1994


def test_http_date_without_date_header_uses_local_now() -> None:
    now = datetime(2015, 10, 21, 7, 28, 0, tzinfo=UTC)
    value = "Wed, 21 Oct 2015 07:28:10 GMT"
    assert parse_retry_after_value(value, now=now) == 10.0


def test_past_http_date_floors_at_zero() -> None:
    now = datetime(2015, 10, 21, 7, 29, 0, tzinfo=UTC)
    value = "Wed, 21 Oct 2015 07:28:00 GMT"
    assert parse_retry_after_value(value, now=now) == 0.0


def test_invalid_retry_after_returns_none() -> None:
    assert parse_retry_after("soon") is None
    assert parse_retry_after({"X-Other": "1"}) is None


def test_header_lookup_is_case_insensitive() -> None:
    assert parse_retry_after({"retry-after": "4"}) == 4.0


def test_retry_after_from_exception_attribute_and_response() -> None:
    class HintedError(Exception):
        retry_after = 7

    class Response:
        def __init__(self) -> None:
            self.headers = {
                "Retry-After": "9",
                "Date": "Wed, 21 Oct 2015 07:28:00 GMT",
            }

    class StatusError(Exception):
        def __init__(self) -> None:
            self.response = Response()

    assert retry_after_from_exception(HintedError()) == 7.0
    assert retry_after_from_exception(StatusError()) == 9.0


def test_clock_skew_does_not_change_date_header_math() -> None:
    retry_at = datetime(2026, 8, 4, 12, 0, 30, tzinfo=UTC)
    server_now = retry_at - timedelta(seconds=30)
    headers = {
        "Retry-After": retry_at.strftime("%a, %d %b %Y %H:%M:%S GMT"),
        "Date": server_now.strftime("%a, %d %b %Y %H:%M:%S GMT"),
    }
    fast_client = server_now + timedelta(seconds=40)
    slow_client = server_now - timedelta(seconds=40)
    assert parse_retry_after(headers, now=fast_client) == 30.0
    assert parse_retry_after(headers, now=slow_client) == 30.0
