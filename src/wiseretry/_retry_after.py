"""Parse HTTP Retry-After values, including clock-skew-safe HTTP-dates."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any


def _header_get(headers: object, name: str) -> str | None:
    if headers is None:
        return None
    getter = getattr(headers, "get", None)
    if callable(getter):
        for key in (name, name.lower(), name.title(), name.upper()):
            value = getter(key)
            if value is not None:
                return str(value)
    if isinstance(headers, Mapping):
        lowered = {str(key).lower(): value for key, value in headers.items()}
        value = lowered.get(name.lower())
        if value is not None:
            return str(value)
    return None


def parse_http_date(value: str) -> datetime | None:
    """Parse any of the three HTTP-date formats into an aware UTC datetime."""
    try:
        parsed = parsedate_to_datetime(value)
    except (TypeError, ValueError, IndexError, OverflowError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def parse_retry_after_value(
    value: str,
    *,
    date_header: str | None = None,
    now: datetime | None = None,
) -> float | None:
    """Return seconds to wait for a Retry-After field, or None if invalid.

    Delay-seconds are relative to receipt. An HTTP-date is subtracted from
    the response ``Date`` header when present so client clock skew cannot
    shrink or inflate the wait. If ``Date`` is missing, local ``now`` is
    used as a fallback.
    """
    text = value.strip()
    if not text:
        return None

    if _is_delay_seconds(text):
        delay = float(text)
        return delay if delay >= 0 else None

    retry_at = parse_http_date(text)
    if retry_at is None:
        return None

    if date_header:
        server_now = parse_http_date(date_header)
        if server_now is not None:
            return max(0.0, (retry_at - server_now).total_seconds())

    local_now = now if now is not None else datetime.now(UTC)
    if local_now.tzinfo is None:
        local_now = local_now.replace(tzinfo=UTC)
    return max(0.0, (retry_at - local_now.astimezone(UTC)).total_seconds())


def parse_retry_after(
    headers: Mapping[str, Any] | str,
    *,
    now: datetime | None = None,
) -> float | None:
    """Parse Retry-After from a header mapping or a raw header value."""
    if isinstance(headers, str):
        return parse_retry_after_value(headers, now=now)

    retry_after = _header_get(headers, "Retry-After")
    if retry_after is None:
        return None
    date_header = _header_get(headers, "Date")
    return parse_retry_after_value(retry_after, date_header=date_header, now=now)


def retry_after_from_exception(exc: BaseException) -> float | None:
    """Extract a wait hint from an exception, if one is present."""
    hinted = getattr(exc, "retry_after", None)
    if isinstance(hinted, (int, float)) and not isinstance(hinted, bool):
        return max(0.0, float(hinted))

    response = getattr(exc, "response", None)
    if response is not None:
        headers = getattr(response, "headers", None)
        parsed = parse_retry_after(headers) if headers is not None else None
        if parsed is not None:
            return parsed

    headers = getattr(exc, "headers", None)
    if headers is not None:
        return parse_retry_after(headers)
    return None


def _is_delay_seconds(text: str) -> bool:
    if text.isdigit():
        return True
    if text.count(".") == 1:
        whole, frac = text.split(".")
        return whole.isdigit() and frac.isdigit()
    return False
