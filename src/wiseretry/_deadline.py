"""Ambient wall-clock deadlines shared by nested retries."""

from __future__ import annotations

from contextvars import ContextVar, Token
from types import TracebackType

from wiseretry._clock import monotonic

_deadline_at: ContextVar[float | None] = ContextVar(
    "wiseretry_deadline_at", default=None
)


def current_deadline() -> float | None:
    """Return the monotonic instant of the active deadline, if any."""
    return _deadline_at.get()


def time_remaining() -> float | None:
    """Return seconds left on the active deadline, or None if unset."""
    deadline_at = _deadline_at.get()
    if deadline_at is None:
        return None
    return max(0.0, deadline_at - monotonic())


def resolve_deadline(*, timeout: float | None, started_at: float) -> float | None:
    """Combine a per-call timeout with any ambient deadline.

    Nested limits only shorten the budget. The earliest instant wins.
    """
    candidates: list[float] = []
    if timeout is not None:
        candidates.append(started_at + timeout)
    ambient = _deadline_at.get()
    if ambient is not None:
        candidates.append(ambient)
    if not candidates:
        return None
    return min(candidates)


class deadline:
    """Limit nested work to ``seconds`` of wall-clock time.

    Works as both a sync and async context manager. Nested deadlines keep
    the earlier expiry.
    """

    def __init__(self, seconds: float) -> None:
        if seconds < 0:
            raise ValueError("deadline seconds must be >= 0")
        self.seconds = seconds
        self._token: Token[float | None] | None = None

    def _enter(self) -> deadline:
        new_deadline = monotonic() + self.seconds
        current = _deadline_at.get()
        if current is not None:
            new_deadline = min(new_deadline, current)
        self._token = _deadline_at.set(new_deadline)
        return self

    def _exit(self) -> None:
        if self._token is not None:
            _deadline_at.reset(self._token)
            self._token = None

    def __enter__(self) -> deadline:
        return self._enter()

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self._exit()

    async def __aenter__(self) -> deadline:
        return self._enter()

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self._exit()
