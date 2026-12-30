"""Exponential backoff with optional full jitter."""

from __future__ import annotations

import random
from typing import Literal

JitterMode = Literal["full", "none"]


def backoff_cap(attempt: int, *, base: float, max_delay: float) -> float:
    """Return the unjittered delay ceiling for a 0-indexed retry attempt."""
    if attempt < 0:
        raise ValueError("attempt must be >= 0")
    if base < 0:
        raise ValueError("base must be >= 0")
    if max_delay < 0:
        raise ValueError("max_delay must be >= 0")
    return min(max_delay, base * (2**attempt))


def compute_backoff(
    attempt: int,
    *,
    base: float,
    max_delay: float,
    jitter: JitterMode = "full",
    rng: random.Random | None = None,
) -> float:
    """Return seconds to wait before the next attempt.

    Full jitter draws uniformly from ``[0, cap]``, which spreads retries
    from many clients instead of lining them up on the same instant.
    """
    cap = backoff_cap(attempt, base=base, max_delay=max_delay)
    if jitter == "none" or cap == 0:
        return cap
    if jitter != "full":
        raise ValueError(f"unsupported jitter mode: {jitter!r}")
    draw = rng.uniform if rng is not None else random.uniform
    return float(draw(0.0, cap))


def retry_after_jitter(
    retry_after: float,
    *,
    rng: random.Random | None = None,
) -> float:
    """Add a small spread on top of a server-specified wait."""
    if retry_after < 0:
        raise ValueError("retry_after must be >= 0")
    spread = min(1.0, max(0.05, retry_after * 0.1))
    draw = rng.uniform if rng is not None else random.uniform
    return retry_after + float(draw(0.0, spread))
