"""Budget-aware retries for Python."""

from wiseretry._budget import RetryBudget
from wiseretry._deadline import deadline, time_remaining
from wiseretry._retry import RetryState, retry, retry_call, retry_call_async
from wiseretry._retry_after import parse_retry_after
from wiseretry.stream import (
    TextCheckpoint,
    continue_prompt,
    retry_aiter,
    retry_iter,
    retry_stream,
)

__all__ = [
    "RetryBudget",
    "RetryState",
    "TextCheckpoint",
    "continue_prompt",
    "deadline",
    "parse_retry_after",
    "retry",
    "retry_aiter",
    "retry_call",
    "retry_call_async",
    "retry_iter",
    "retry_stream",
    "time_remaining",
]

__version__ = "0.2.0"
