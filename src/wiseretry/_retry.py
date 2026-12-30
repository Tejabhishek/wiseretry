"""Sync and async retry loops with shared stop conditions."""

from __future__ import annotations

import asyncio
import inspect
import logging
import random
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from functools import wraps
from typing import Any, Literal, ParamSpec, TypeVar, cast

from wiseretry._backoff import JitterMode, compute_backoff, retry_after_jitter
from wiseretry._budget import RetryBudget
from wiseretry._clock import async_sleep, monotonic, sleep
from wiseretry._deadline import current_deadline, resolve_deadline
from wiseretry._retry_after import retry_after_from_exception
from wiseretry.testing import fast_retries_enabled

P = ParamSpec("P")
R = TypeVar("R")

OnExceptions = (
    type[BaseException]
    | tuple[type[BaseException], ...]
    | Callable[[BaseException], bool]
)
GiveUp = Callable[[BaseException], bool]
RetryIfResult = Callable[[Any], bool]
BeforeSleep = Callable[["RetryState"], None]
StopReason = Literal["attempts", "timeout", "deadline", "budget", "non_retryable"]

_DEFAULT_LOGGER = logging.getLogger("wiseretry")
_DEFAULT_LOGGER.addHandler(logging.NullHandler())
_FATAL = (KeyboardInterrupt, SystemExit, GeneratorExit)


@dataclass(frozen=True)
class RetryState:
    """Snapshot passed to ``before_sleep`` and attached to give-up notes."""

    attempt: int
    wait: float
    elapsed: float
    exception: BaseException | None = None
    result: Any = None
    stop_reason: StopReason | None = None
    checkpoint: Any = None


@dataclass(frozen=True)
class RetryPolicy:
    on: OnExceptions
    attempts: int
    timeout: float | None
    base: float
    max_delay: float
    max_retry_after: float
    jitter: JitterMode
    budget: RetryBudget | None
    retry_if_result: RetryIfResult | None
    giveup: GiveUp | None
    before_sleep: BeforeSleep | None
    logger: logging.Logger | None
    rng: random.Random | None


def retry(
    *,
    on: OnExceptions,
    attempts: int = 5,
    timeout: float | None = 30.0,
    base: float = 0.1,
    max_delay: float = 8.0,
    max_retry_after: float = 60.0,
    jitter: JitterMode = "full",
    budget: RetryBudget | None = None,
    retry_if_result: RetryIfResult | None = None,
    giveup: GiveUp | None = None,
    before_sleep: BeforeSleep | None = None,
    logger: logging.Logger | Literal[False] | None = None,
    rng: random.Random | None = None,
) -> Callable[[Callable[P, R]], Callable[P, R]]:
    """Retry a sync or async callable with jitter, deadlines, and budgets.

    ``on`` is required so retries stay limited to failures the caller named.
    The original exception is re-raised when retrying stops.
    If the next wait would exceed the remaining timeout or deadline,
    retrying stops immediately instead of sleeping past the clock.
    """
    policy = _build_policy(
        on=on,
        attempts=attempts,
        timeout=timeout,
        base=base,
        max_delay=max_delay,
        max_retry_after=max_retry_after,
        jitter=jitter,
        budget=budget,
        retry_if_result=retry_if_result,
        giveup=giveup,
        before_sleep=before_sleep,
        logger=logger,
        rng=rng,
    )

    def decorator(fn: Callable[P, R]) -> Callable[P, R]:
        from wiseretry.stream import reject_generator_retry

        reject_generator_retry(fn)
        if inspect.iscoroutinefunction(fn):

            @wraps(fn)
            async def async_wrapper(*args: P.args, **kwargs: P.kwargs) -> Any:
                return await _run_async(
                    cast(Callable[P, Awaitable[Any]], fn),
                    args,
                    kwargs,
                    policy,
                )

            return cast(Callable[P, R], async_wrapper)

        @wraps(fn)
        def sync_wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
            return cast(R, _run_sync(fn, args, kwargs, policy))

        return sync_wrapper

    return decorator


def retry_call(
    fn: Callable[..., R],
    /,
    *args: Any,
    on: OnExceptions,
    attempts: int = 5,
    timeout: float | None = 30.0,
    base: float = 0.1,
    max_delay: float = 8.0,
    max_retry_after: float = 60.0,
    jitter: JitterMode = "full",
    budget: RetryBudget | None = None,
    retry_if_result: RetryIfResult | None = None,
    giveup: GiveUp | None = None,
    before_sleep: BeforeSleep | None = None,
    logger: logging.Logger | Literal[False] | None = None,
    rng: random.Random | None = None,
    fn_kwargs: Mapping[str, Any] | None = None,
) -> R:
    """Call ``fn`` with retry policy, useful when config is chosen at runtime."""
    wrapped = retry(
        on=on,
        attempts=attempts,
        timeout=timeout,
        base=base,
        max_delay=max_delay,
        max_retry_after=max_retry_after,
        jitter=jitter,
        budget=budget,
        retry_if_result=retry_if_result,
        giveup=giveup,
        before_sleep=before_sleep,
        logger=logger,
        rng=rng,
    )(fn)
    return wrapped(*args, **dict(fn_kwargs or {}))


async def retry_call_async(
    fn: Callable[..., Awaitable[R]],
    /,
    *args: Any,
    on: OnExceptions,
    attempts: int = 5,
    timeout: float | None = 30.0,
    base: float = 0.1,
    max_delay: float = 8.0,
    max_retry_after: float = 60.0,
    jitter: JitterMode = "full",
    budget: RetryBudget | None = None,
    retry_if_result: RetryIfResult | None = None,
    giveup: GiveUp | None = None,
    before_sleep: BeforeSleep | None = None,
    logger: logging.Logger | Literal[False] | None = None,
    rng: random.Random | None = None,
    fn_kwargs: Mapping[str, Any] | None = None,
) -> R:
    """Async counterpart of :func:`retry_call`."""
    wrapped = retry(
        on=on,
        attempts=attempts,
        timeout=timeout,
        base=base,
        max_delay=max_delay,
        max_retry_after=max_retry_after,
        jitter=jitter,
        budget=budget,
        retry_if_result=retry_if_result,
        giveup=giveup,
        before_sleep=before_sleep,
        logger=logger,
        rng=rng,
    )(fn)
    result = wrapped(*args, **dict(fn_kwargs or {}))
    if inspect.isawaitable(result):
        return await result
    return cast(R, result)


def _build_policy(
    *,
    on: OnExceptions,
    attempts: int,
    timeout: float | None,
    base: float,
    max_delay: float,
    max_retry_after: float,
    jitter: JitterMode,
    budget: RetryBudget | None,
    retry_if_result: RetryIfResult | None,
    giveup: GiveUp | None,
    before_sleep: BeforeSleep | None,
    logger: logging.Logger | Literal[False] | None,
    rng: random.Random | None,
) -> RetryPolicy:
    if attempts < 1:
        raise ValueError("attempts must be >= 1")
    if timeout is not None and timeout < 0:
        raise ValueError("timeout must be >= 0")
    if base < 0:
        raise ValueError("base must be >= 0")
    if max_delay < 0:
        raise ValueError("max_delay must be >= 0")
    if max_retry_after < 0:
        raise ValueError("max_retry_after must be >= 0")
    if jitter not in ("full", "none"):
        raise ValueError("jitter must be 'full' or 'none'")
    resolved_logger: logging.Logger | None
    if logger is False:
        resolved_logger = None
    elif logger is None:
        resolved_logger = _DEFAULT_LOGGER
    else:
        resolved_logger = logger
    return RetryPolicy(
        on=on,
        attempts=attempts,
        timeout=timeout,
        base=base,
        max_delay=max_delay,
        max_retry_after=max_retry_after,
        jitter=jitter,
        budget=budget,
        retry_if_result=retry_if_result,
        giveup=giveup,
        before_sleep=before_sleep,
        logger=resolved_logger,
        rng=rng,
    )


def _run_sync(
    fn: Callable[..., Any],
    args: tuple[Any, ...],
    kwargs: dict[str, Any],
    policy: RetryPolicy,
) -> Any:
    started_at = monotonic()
    deadline_at = resolve_deadline(timeout=policy.timeout, started_at=started_at)
    if policy.budget is not None:
        policy.budget.record_call()

    attempt = 1
    last_result: Any = None
    while True:
        try:
            result = fn(*args, **kwargs)
        except _FATAL:
            raise
        except Exception as exc:
            decision = _after_exception(exc, policy, attempt, started_at, deadline_at)
            if decision.stop_reason is not None:
                _reraise(exc, decision.stop_reason)
            _emit_sleep(policy, decision)
            sleep(_sleep_seconds(decision.wait))
            attempt += 1
            continue

        if policy.retry_if_result is not None and policy.retry_if_result(result):
            last_result = result
            decision = _after_result(result, policy, attempt, started_at, deadline_at)
            if decision.stop_reason is not None:
                return last_result
            _emit_sleep(policy, decision)
            sleep(_sleep_seconds(decision.wait))
            attempt += 1
            continue
        return result


async def _run_async(
    fn: Callable[..., Awaitable[Any]],
    args: tuple[Any, ...],
    kwargs: dict[str, Any],
    policy: RetryPolicy,
) -> Any:
    started_at = monotonic()
    deadline_at = resolve_deadline(timeout=policy.timeout, started_at=started_at)
    if policy.budget is not None:
        policy.budget.record_call()

    attempt = 1
    last_result: Any = None
    while True:
        try:
            result = await fn(*args, **kwargs)
        except _FATAL:
            raise
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            decision = _after_exception(exc, policy, attempt, started_at, deadline_at)
            if decision.stop_reason is not None:
                _reraise(exc, decision.stop_reason)
            _emit_sleep(policy, decision)
            await async_sleep(_sleep_seconds(decision.wait))
            attempt += 1
            continue

        if policy.retry_if_result is not None and policy.retry_if_result(result):
            last_result = result
            decision = _after_result(result, policy, attempt, started_at, deadline_at)
            if decision.stop_reason is not None:
                return last_result
            _emit_sleep(policy, decision)
            await async_sleep(_sleep_seconds(decision.wait))
            attempt += 1
            continue
        return result


@dataclass(frozen=True)
class _Decision:
    wait: float
    stop_reason: StopReason | None
    exception: BaseException | None = None
    result: Any = None
    attempt: int = 1
    elapsed: float = 0.0


def _after_exception(
    exc: Exception,
    policy: RetryPolicy,
    attempt: int,
    started_at: float,
    deadline_at: float | None,
) -> _Decision:
    elapsed = monotonic() - started_at
    if not _is_retryable(exc, policy):
        return _Decision(
            0.0,
            "non_retryable",
            exception=exc,
            attempt=attempt,
            elapsed=elapsed,
        )
    return _schedule_retry(
        policy,
        attempt,
        started_at,
        deadline_at,
        exception=exc,
        elapsed=elapsed,
    )


def _after_result(
    result: Any,
    policy: RetryPolicy,
    attempt: int,
    started_at: float,
    deadline_at: float | None,
) -> _Decision:
    elapsed = monotonic() - started_at
    return _schedule_retry(
        policy,
        attempt,
        started_at,
        deadline_at,
        result=result,
        elapsed=elapsed,
    )


def _schedule_retry(
    policy: RetryPolicy,
    attempt: int,
    started_at: float,
    deadline_at: float | None,
    *,
    exception: BaseException | None = None,
    result: Any = None,
    elapsed: float,
) -> _Decision:
    if attempt >= policy.attempts:
        return _Decision(
            0.0,
            "attempts",
            exception=exception,
            result=result,
            attempt=attempt,
            elapsed=elapsed,
        )

    wait = _compute_wait(policy, attempt, exception)
    remaining = _remaining(deadline_at)
    # Fail immediately when Retry-After or backoff cannot finish before the
    # timeout or ambient deadline. Sleeping until the clock expires only
    # delays the error the caller will see anyway.
    if remaining is not None and (remaining <= 0 or wait > remaining):
        reason: StopReason = (
            "deadline" if _stopped_by_ambient(policy, started_at) else "timeout"
        )
        return _Decision(
            wait,
            reason,
            exception=exception,
            result=result,
            attempt=attempt,
            elapsed=elapsed,
        )

    # Check the clock before spending budget so a doomed retry does not
    # consume allowance that a later call could still use.
    if policy.budget is not None and not policy.budget.allow_retry():
        return _Decision(
            wait,
            "budget",
            exception=exception,
            result=result,
            attempt=attempt,
            elapsed=elapsed,
        )

    if remaining is not None and monotonic() >= (deadline_at or 0.0):
        reason = "deadline" if _stopped_by_ambient(policy, started_at) else "timeout"
        return _Decision(
            wait,
            reason,
            exception=exception,
            result=result,
            attempt=attempt,
            elapsed=elapsed,
        )

    return _Decision(
        wait, None, exception=exception, result=result, attempt=attempt, elapsed=elapsed
    )


def _compute_wait(
    policy: RetryPolicy,
    attempt: int,
    exception: BaseException | None,
) -> float:
    backoff = compute_backoff(
        attempt - 1,
        base=policy.base,
        max_delay=policy.max_delay,
        jitter=policy.jitter,
        rng=policy.rng,
    )
    if exception is None:
        return backoff
    hinted = retry_after_from_exception(exception)
    if hinted is None:
        return backoff
    capped = min(hinted, policy.max_retry_after)
    honored = retry_after_jitter(capped, rng=policy.rng)
    return max(backoff, honored)


def _is_retryable(exc: Exception, policy: RetryPolicy) -> bool:
    if policy.giveup is not None and policy.giveup(exc):
        return False
    on = policy.on
    if callable(on) and not isinstance(on, type):
        return bool(on(exc))
    exceptions = on if isinstance(on, tuple) else (on,)
    return isinstance(exc, exceptions)


def _remaining(deadline_at: float | None) -> float | None:
    if deadline_at is None:
        return None
    return deadline_at - monotonic()


def _stopped_by_ambient(policy: RetryPolicy, started_at: float) -> bool:
    ambient = current_deadline()
    if ambient is None:
        return False
    if policy.timeout is None:
        return True
    call_deadline = started_at + policy.timeout
    return ambient <= call_deadline


def _sleep_seconds(wait: float) -> float:
    if fast_retries_enabled():
        return 0.0
    return max(0.0, wait)


def _emit_sleep(policy: RetryPolicy, decision: _Decision) -> None:
    state = RetryState(
        attempt=decision.attempt,
        wait=decision.wait,
        elapsed=decision.elapsed,
        exception=decision.exception,
        result=decision.result,
    )
    if policy.logger is not None:
        policy.logger.warning(
            "attempt %s failed; retrying in %.3fs",
            decision.attempt,
            decision.wait,
            exc_info=decision.exception,
        )
    if policy.before_sleep is not None:
        policy.before_sleep(state)


def _reraise(exc: Exception, reason: StopReason) -> None:
    exc.add_note(f"wiseretry stopped: {reason}")
    raise exc
