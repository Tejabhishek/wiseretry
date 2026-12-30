"""Checkpointed retry for sync and async streams."""

from __future__ import annotations

import asyncio
import inspect
import random
from collections import deque
from collections.abc import (
    AsyncIterable,
    AsyncIterator,
    Callable,
    Hashable,
    Iterable,
    Iterator,
)
from dataclasses import dataclass, field
from functools import wraps
from typing import Any, Literal, ParamSpec, TypeVar, cast

from wiseretry._budget import RetryBudget
from wiseretry._clock import async_sleep, monotonic, sleep
from wiseretry._deadline import resolve_deadline
from wiseretry._retry import (
    BeforeSleep,
    GiveUp,
    OnExceptions,
    RetryPolicy,
    RetryState,
    StopReason,
    _after_exception,
    _build_policy,
    _remaining,
    _reraise,
    _sleep_seconds,
    _stopped_by_ambient,
)

P = ParamSpec("P")
T = TypeVar("T")

CheckpointFn = Callable[[T], Any]
IdentityFn = Callable[[T], Hashable]
OpenStream = Callable[[Any], Iterable[T]]
OpenAsyncStream = Callable[[Any], AsyncIterable[T]]
TextExtract = Callable[[Any], str | None]

_DEFAULT_DEDUP = 32
_FATAL = (KeyboardInterrupt, SystemExit, GeneratorExit)
_STREAM_END = object()


class TextCheckpoint:
    """Accumulate streamed text so a retry can resume from the prefix."""

    def __init__(self, extract: TextExtract | None = None) -> None:
        self.text = ""
        self._extract = extract

    def __call__(self, item: Any) -> str:
        """Append one chunk and return the text received so far."""
        piece = item if self._extract is None else self._extract(item)
        if piece is None or piece == "":
            return self.text
        if not isinstance(piece, str):
            raise TypeError("text checkpoint pieces must be str")
        self.text += piece
        return self.text


def continue_prompt(
    prompt: str,
    prefix: str | None,
    *,
    instruction: str = (
        "Continue the answer from where it stopped. "
        "Do not repeat the text already written."
    ),
) -> str:
    """Build a resume prompt from the user prompt and the partial answer."""
    if not prefix:
        return prompt
    return (
        f"{prompt}\n\n"
        f"Partial answer already shown to the user:\n{prefix}\n\n"
        f"{instruction}"
    )


def retry_iter(
    open_stream: OpenStream[T],
    /,
    *,
    on: OnExceptions,
    checkpoint: CheckpointFn[T] | None = None,
    identity: IdentityFn[T] | None = None,
    dedup: int | None = None,
    attempts: int = 5,
    timeout: float | None = 30.0,
    base: float = 0.1,
    max_delay: float = 8.0,
    max_retry_after: float = 60.0,
    jitter: Literal["full", "none"] = "full",
    budget: RetryBudget | None = None,
    giveup: GiveUp | None = None,
    before_sleep: BeforeSleep | None = None,
    logger: Any = None,
    rng: random.Random | None = None,
) -> Iterator[T]:
    """Yield items from ``open_stream``, resuming from the last checkpoint.

    ``open_stream(checkpoint)`` is called with ``None`` first, then with the
    latest checkpoint after a retryable failure. Items already yielded are
    skipped when ``identity`` is set.
    """
    session = _make_session(
        on=on,
        checkpoint=checkpoint,
        identity=identity,
        dedup=dedup,
        attempts=attempts,
        timeout=timeout,
        base=base,
        max_delay=max_delay,
        max_retry_after=max_retry_after,
        jitter=jitter,
        budget=budget,
        giveup=giveup,
        before_sleep=before_sleep,
        logger=logger,
        rng=rng,
    )
    session.start()
    yield from _run_sync_stream(open_stream, session)


def retry_aiter(
    open_stream: OpenAsyncStream[T],
    /,
    *,
    on: OnExceptions,
    checkpoint: CheckpointFn[T] | None = None,
    identity: IdentityFn[T] | None = None,
    dedup: int | None = None,
    idle_timeout: float | None = None,
    attempts: int = 5,
    timeout: float | None = 30.0,
    base: float = 0.1,
    max_delay: float = 8.0,
    max_retry_after: float = 60.0,
    jitter: Literal["full", "none"] = "full",
    budget: RetryBudget | None = None,
    giveup: GiveUp | None = None,
    before_sleep: BeforeSleep | None = None,
    logger: Any = None,
    rng: random.Random | None = None,
) -> AsyncIterator[T]:
    """Async counterpart of :func:`retry_iter`.

    ``idle_timeout`` retries when the stream produces no item for that many
    seconds. Include ``TimeoutError`` in ``on`` so a stall can resume.
    """
    if idle_timeout is not None and idle_timeout < 0:
        raise ValueError("idle_timeout must be >= 0")
    session = _make_session(
        on=on,
        checkpoint=checkpoint,
        identity=identity,
        dedup=dedup,
        attempts=attempts,
        timeout=timeout,
        base=base,
        max_delay=max_delay,
        max_retry_after=max_retry_after,
        jitter=jitter,
        budget=budget,
        giveup=giveup,
        before_sleep=before_sleep,
        logger=logger,
        rng=rng,
        idle_timeout=idle_timeout,
    )

    async def iterate() -> AsyncIterator[T]:
        session.start()
        async for item in _run_async_stream(open_stream, session):
            yield item

    return iterate()


def retry_stream(
    *,
    on: OnExceptions,
    checkpoint: CheckpointFn[Any] | None = None,
    identity: IdentityFn[Any] | None = None,
    dedup: int | None = None,
    idle_timeout: float | None = None,
    checkpoint_kw: str = "checkpoint",
    attempts: int = 5,
    timeout: float | None = 30.0,
    base: float = 0.1,
    max_delay: float = 8.0,
    max_retry_after: float = 60.0,
    jitter: Literal["full", "none"] = "full",
    budget: RetryBudget | None = None,
    giveup: GiveUp | None = None,
    before_sleep: BeforeSleep | None = None,
    logger: Any = None,
    rng: random.Random | None = None,
) -> Callable[[Callable[P, Any]], Callable[P, Any]]:
    """Decorate a generator so a mid-stream failure resumes from a checkpoint.

    The wrapped generator must accept ``checkpoint=`` (or ``checkpoint_kw``).
    """

    def decorator(fn: Callable[P, Any]) -> Callable[P, Any]:
        if inspect.isasyncgenfunction(fn):

            @wraps(fn)
            async def async_wrapper(
                *args: P.args, **kwargs: P.kwargs
            ) -> AsyncIterator[Any]:
                def open_stream(resume_from: Any) -> AsyncIterable[Any]:
                    call_kwargs = dict(kwargs)
                    call_kwargs[checkpoint_kw] = resume_from
                    return cast(
                        AsyncIterable[Any],
                        fn(*args, **cast(Any, call_kwargs)),
                    )

                async for item in retry_aiter(
                    open_stream,
                    on=on,
                    checkpoint=checkpoint,
                    identity=identity,
                    dedup=dedup,
                    idle_timeout=idle_timeout,
                    attempts=attempts,
                    timeout=timeout,
                    base=base,
                    max_delay=max_delay,
                    max_retry_after=max_retry_after,
                    jitter=jitter,
                    budget=budget,
                    giveup=giveup,
                    before_sleep=before_sleep,
                    logger=logger,
                    rng=rng,
                ):
                    yield item

            return async_wrapper

        if not inspect.isgeneratorfunction(fn):
            raise TypeError("retry_stream requires a generator function")
        if idle_timeout is not None:
            raise ValueError("idle_timeout is supported on async streams only")

        @wraps(fn)
        def sync_wrapper(*args: P.args, **kwargs: P.kwargs) -> Iterator[Any]:
            def open_stream(resume_from: Any) -> Iterable[Any]:
                call_kwargs = dict(kwargs)
                call_kwargs[checkpoint_kw] = resume_from
                return cast(Iterable[Any], fn(*args, **cast(Any, call_kwargs)))

            yield from retry_iter(
                open_stream,
                on=on,
                checkpoint=checkpoint,
                identity=identity,
                dedup=dedup,
                attempts=attempts,
                timeout=timeout,
                base=base,
                max_delay=max_delay,
                max_retry_after=max_retry_after,
                jitter=jitter,
                budget=budget,
                giveup=giveup,
                before_sleep=before_sleep,
                logger=logger,
                rng=rng,
            )

        return sync_wrapper

    return decorator


def reject_generator_retry(fn: Callable[..., Any]) -> None:
    """Raise when ``@retry`` is applied to a generator function."""
    if inspect.isgeneratorfunction(fn) or inspect.isasyncgenfunction(fn):
        raise TypeError(
            "retry() does not wrap generators; use retry_stream() or retry_iter()"
        )


@dataclass
class _StreamSession:
    policy: RetryPolicy
    checkpoint: CheckpointFn[Any] | None
    identity: IdentityFn[Any] | None
    dedup: int
    idle_timeout: float | None = None
    last_checkpoint: Any = None
    yielded: int = 0
    attempt: int = 1
    pending_wait: float = 0.0
    started_at: float = 0.0
    deadline_at: float | None = None
    _seen: set[Hashable] = field(default_factory=set)
    _order: deque[Hashable] = field(default_factory=deque)

    def start(self) -> None:
        self.started_at = monotonic()
        self.deadline_at = resolve_deadline(
            timeout=self.policy.timeout,
            started_at=self.started_at,
        )
        if self.policy.budget is not None:
            self.policy.budget.record_call()

    def accept(self, item: Any) -> bool:
        """Return False when this item was already yielded after a resume."""
        if self.identity is not None and self.dedup > 0:
            key = self.identity(item)
            if key in self._seen:
                return False
        else:
            key = None
        checkpoint = self.checkpoint(item) if self.checkpoint is not None else None
        if key is None:
            key = self._identity_of(item, checkpoint)
            if key is not None and key in self._seen:
                return False
        if self.checkpoint is not None:
            self.last_checkpoint = checkpoint
        elif key is not None:
            self.last_checkpoint = key
        else:
            self.last_checkpoint = item
        if key is not None:
            self._remember(key)
        self.yielded += 1
        return True

    def _identity_of(self, item: Any, checkpoint: Any) -> Hashable | None:
        if self.dedup <= 0:
            return None
        if self.identity is not None:
            return self.identity(item)
        if self.checkpoint is not None:
            return checkpoint if isinstance(checkpoint, Hashable) else None
        return item if isinstance(item, Hashable) else None

    def _remember(self, key: Hashable) -> None:
        if key in self._seen:
            return
        self._seen.add(key)
        self._order.append(key)
        if len(self._order) > self.dedup:
            old = self._order.popleft()
            self._seen.discard(old)


def _make_session(
    *,
    on: OnExceptions,
    checkpoint: CheckpointFn[Any] | None,
    identity: IdentityFn[Any] | None,
    dedup: int | None,
    attempts: int,
    timeout: float | None,
    base: float,
    max_delay: float,
    max_retry_after: float,
    jitter: Literal["full", "none"],
    budget: RetryBudget | None,
    giveup: GiveUp | None,
    before_sleep: BeforeSleep | None,
    logger: Any,
    rng: random.Random | None,
    idle_timeout: float | None = None,
) -> _StreamSession:
    policy = _build_policy(
        on=on,
        attempts=attempts,
        timeout=timeout,
        base=base,
        max_delay=max_delay,
        max_retry_after=max_retry_after,
        jitter=jitter,
        budget=budget,
        retry_if_result=None,
        giveup=giveup,
        before_sleep=before_sleep,
        logger=logger,
        rng=rng,
    )
    return _StreamSession(
        policy=policy,
        checkpoint=checkpoint,
        identity=identity,
        dedup=_dedup_window(identity, dedup),
        idle_timeout=idle_timeout,
    )


def _dedup_window(identity: IdentityFn[Any] | None, dedup: int | None) -> int:
    if dedup is not None and dedup < 0:
        raise ValueError("dedup must be >= 0")
    if identity is None:
        return 0 if dedup is None else dedup
    return _DEFAULT_DEDUP if dedup is None else dedup


def _run_sync_stream(
    open_stream: OpenStream[T],
    session: _StreamSession,
) -> Iterator[T]:
    while True:
        stream: Iterable[T] | None = None
        try:
            _raise_if_expired(session)
            stream = open_stream(session.last_checkpoint)
            for item in stream:
                _raise_if_expired(session)
                if session.accept(item):
                    yield item
            return
        except _FATAL:
            raise
        except Exception as exc:
            _retry_or_raise(session, exc)
            sleep(_sleep_seconds(session.pending_wait))
        finally:
            _close_sync(stream)


async def _run_async_stream(
    open_stream: OpenAsyncStream[T],
    session: _StreamSession,
) -> AsyncIterator[T]:
    while True:
        stream: AsyncIterable[T] | None = None
        try:
            _raise_if_expired(session)
            stream = open_stream(session.last_checkpoint)
            iterator = stream.__aiter__()
            while True:
                item = await _anext(iterator, session)
                if item is _STREAM_END:
                    return
                _raise_if_expired(session)
                if session.accept(item):
                    yield item
        except _FATAL:
            raise
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            _retry_or_raise(session, exc)
            await async_sleep(_sleep_seconds(session.pending_wait))
        finally:
            await _close_async(stream)


async def _anext(iterator: AsyncIterator[T], session: _StreamSession) -> Any:
    remaining = _remaining(session.deadline_at)
    idle = session.idle_timeout
    if remaining is not None and remaining <= 0:
        _raise_expired(session)

    limit: float | None = idle
    stop_on_timeout = False
    if remaining is not None and (limit is None or remaining <= limit):
        limit = remaining
        stop_on_timeout = True

    try:
        if limit is None:
            return await anext(iterator)
        return await asyncio.wait_for(anext(iterator), limit)
    except StopAsyncIteration:
        return _STREAM_END
    except TimeoutError as exc:
        if stop_on_timeout:
            _raise_expired(session)
        raise TimeoutError("stream produced no item before idle_timeout") from exc


def _retry_or_raise(session: _StreamSession, exc: Exception) -> None:
    if _expired(session):
        _reraise(exc, _stop_reason(session))
    decision = _after_exception(
        exc,
        session.policy,
        session.attempt,
        session.started_at,
        session.deadline_at,
    )
    if decision.stop_reason is not None:
        _reraise(exc, decision.stop_reason)
    _emit_stream_sleep(session, decision.wait, decision.elapsed, exc)
    session.attempt += 1
    session.pending_wait = decision.wait


def _emit_stream_sleep(
    session: _StreamSession,
    wait: float,
    elapsed: float,
    exc: Exception,
) -> None:
    state = RetryState(
        attempt=session.attempt,
        wait=wait,
        elapsed=elapsed,
        exception=exc,
        checkpoint=session.last_checkpoint,
    )
    if session.policy.logger is not None:
        session.policy.logger.warning(
            "stream attempt %s failed; retrying in %.3fs",
            session.attempt,
            wait,
            exc_info=exc,
        )
    if session.policy.before_sleep is not None:
        session.policy.before_sleep(state)


def _raise_if_expired(session: _StreamSession) -> None:
    if _expired(session):
        _raise_expired(session)


def _raise_expired(session: _StreamSession) -> None:
    error = TimeoutError("stream exceeded timeout or deadline")
    _reraise(error, _stop_reason(session))


def _stop_reason(session: _StreamSession) -> StopReason:
    if _stopped_by_ambient(session.policy, session.started_at):
        return "deadline"
    return "timeout"


def _expired(session: _StreamSession) -> bool:
    remaining = _remaining(session.deadline_at)
    return remaining is not None and remaining <= 0


def _close_sync(stream: Iterable[Any] | None) -> None:
    close = getattr(stream, "close", None)
    if callable(close):
        close()


async def _close_async(stream: AsyncIterable[Any] | None) -> None:
    aclose = getattr(stream, "aclose", None)
    if not callable(aclose):
        return
    result = aclose()
    if inspect.isawaitable(result):
        await result
