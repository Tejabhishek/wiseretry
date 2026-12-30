"""Resume a broken model stream from the text already received."""

from wiseretry import RetryState
from wiseretry.stream import TextCheckpoint, continue_prompt, retry_iter
from wiseretry.testing import fast_retries

progress = TextCheckpoint()
opens = {"n": 0}


def log_retry(state: RetryState) -> None:
    """Print the drop and the prefix that the next attempt will resume from."""
    print(f"retry {state.attempt}: stream dropped after {state.checkpoint!r}")


def open_stream(prefix: str | None) -> object:
    """Yield a fake token stream that drops once, then continues."""
    opens["n"] += 1
    prompt = continue_prompt("Say hello", prefix)
    if opens["n"] == 1:
        yield "Hello"
        raise ConnectionError("stream dropped")
    assert "Hello" in prompt
    yield " world"


if __name__ == "__main__":
    with fast_retries():
        pieces = retry_iter(
            open_stream,
            on=ConnectionError,
            checkpoint=progress,
            attempts=3,
            timeout=5,
            logger=False,
            jitter="none",
            base=0,
            before_sleep=log_retry,
        )
        print("".join(pieces))
