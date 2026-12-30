from __future__ import annotations

import asyncio

import pytest

from wiseretry import RetryBudget, retry
from wiseretry.stream import (
    TextCheckpoint,
    continue_prompt,
    retry_aiter,
    retry_iter,
    retry_stream,
)
from wiseretry.testing import fake_clock, fast_retries


def test_retry_iter_resumes_from_checkpoint() -> None:
    opens: list[str | None] = []

    def open_stream(checkpoint: str | None) -> list[str]:
        opens.append(checkpoint)
        if checkpoint is None:
            yield "Hel"
            raise ConnectionError("dropped")
        yield "lo"

    with fast_retries():
        items = list(
            retry_iter(
                open_stream,
                on=ConnectionError,
                checkpoint=lambda item: item,
                attempts=3,
                timeout=5,
                logger=False,
                jitter="none",
                base=0,
            )
        )
    assert items == ["Hel", "lo"]
    assert opens == [None, "Hel"]


def test_retry_iter_skips_overlap_after_resume() -> None:
    def open_stream(checkpoint: int | None) -> list[int]:
        start = 1 if checkpoint is None else checkpoint
        yield start
        if start == 1:
            yield 2
            raise ConnectionError("dropped")
        yield start + 1
        yield start + 2

    with fast_retries():
        items = list(
            retry_iter(
                open_stream,
                on=ConnectionError,
                checkpoint=lambda item: item,
                identity=lambda item: item,
                attempts=3,
                timeout=5,
                logger=False,
                jitter="none",
                base=0,
            )
        )
    assert items == [1, 2, 3, 4]


def test_retry_iter_reraises_after_attempts() -> None:
    def open_stream(checkpoint: object) -> list[int]:
        yield 1
        raise ConnectionError("still down")

    with fast_retries(), pytest.raises(ConnectionError, match="still down") as caught:
        list(
            retry_iter(
                open_stream,
                on=ConnectionError,
                attempts=2,
                timeout=5,
                logger=False,
                jitter="none",
                base=0,
            )
        )
    assert any("attempts" in note for note in caught.value.__notes__)


def test_retry_iter_does_not_retry_unnamed_errors() -> None:
    def open_stream(checkpoint: object) -> list[int]:
        yield 1
        raise ValueError("bad cursor")

    with pytest.raises(ValueError, match="bad cursor") as caught:
        list(
            retry_iter(
                open_stream,
                on=ConnectionError,
                attempts=3,
                timeout=5,
                logger=False,
            )
        )
    assert any("non_retryable" in note for note in caught.value.__notes__)


def test_retry_stream_decorator_and_text_checkpoint() -> None:
    progress = TextCheckpoint()
    opens: list[str | None] = []

    @retry_stream(
        on=ConnectionError,
        checkpoint=progress,
        attempts=3,
        timeout=5,
        logger=False,
        jitter="none",
        base=0,
    )
    def stream_answer(prompt: str, checkpoint: str | None = None) -> list[str]:
        opens.append(checkpoint)
        assert prompt == "hello"
        if checkpoint is None:
            yield "Hel"
            raise ConnectionError("dropped")
        yield "lo"

    with fast_retries():
        text = "".join(stream_answer("hello"))
    assert text == "Hello"
    assert progress.text == "Hello"
    assert opens == [None, "Hel"]


def test_continue_prompt_and_text_extract() -> None:
    assert continue_prompt("Write a haiku", None) == "Write a haiku"
    resumed = continue_prompt("Write a haiku", "Silent")
    assert "Silent" in resumed
    assert "Do not repeat" in resumed

    progress = TextCheckpoint(extract=lambda event: event.get("delta"))
    assert progress({"delta": "Hi"}) == "Hi"
    assert progress({"delta": None}) == "Hi"
    with pytest.raises(TypeError):
        progress({"delta": 1})


def test_retry_rejects_generator_functions() -> None:
    with pytest.raises(TypeError, match="retry_stream"):

        @retry(on=RuntimeError, logger=False)
        def stream() -> list[int]:
            yield 1


def test_retry_iter_timeout_stops_mid_stream() -> None:
    def open_stream(checkpoint: object) -> list[int]:
        yield 1
        yield 2

    with fake_clock() as clock, pytest.raises(TimeoutError) as caught:
        items = retry_iter(
            open_stream,
            on=ConnectionError,
            attempts=3,
            timeout=0.05,
            logger=False,
        )
        assert next(items) == 1
        clock.advance(1.0)
        next(items)
    assert any("timeout" in note for note in caught.value.__notes__)


def test_retry_iter_closes_stream_when_caller_stops() -> None:
    closed = {"n": 0}

    def open_stream(checkpoint: object) -> object:
        class Stream:
            def __iter__(self) -> object:
                return self

            def __next__(self) -> int:
                return 1

            def close(self) -> None:
                closed["n"] += 1

        return Stream()

    items = retry_iter(
        open_stream,
        on=ConnectionError,
        attempts=2,
        timeout=5,
        logger=False,
    )
    assert next(items) == 1
    items.close()
    assert closed["n"] == 1


def test_invalid_dedup_and_idle_timeout() -> None:
    def open_stream(checkpoint: object) -> list[int]:
        yield 1

    with pytest.raises(ValueError, match="dedup"):
        list(retry_iter(open_stream, on=ConnectionError, dedup=-1, logger=False))

    async def open_async(checkpoint: object) -> object:
        yield 1

    with pytest.raises(ValueError, match="idle_timeout"):
        retry_aiter(open_async, on=TimeoutError, idle_timeout=-1, logger=False)


def test_retry_iter_honors_budget_and_retry_after() -> None:
    budget = RetryBudget(ratio=0.0, floor_per_second=0.0)

    def open_stream(checkpoint: object) -> list[int]:
        yield 1
        raise ConnectionError("dropped")

    with fast_retries(), pytest.raises(ConnectionError) as caught:
        list(
            retry_iter(
                open_stream,
                on=ConnectionError,
                budget=budget,
                attempts=4,
                timeout=5,
                logger=False,
                jitter="none",
                base=0,
            )
        )
    assert any("budget" in note for note in caught.value.__notes__)

    class HintedError(ConnectionError):
        retry_after = 30

    def hinted_stream(checkpoint: object) -> list[int]:
        yield 1
        raise HintedError("429")

    with fake_clock() as clock, pytest.raises(HintedError) as hinted:
        list(
            retry_iter(
                hinted_stream,
                on=HintedError,
                attempts=3,
                timeout=1,
                logger=False,
                jitter="none",
                base=0,
            )
        )
    assert clock.monotonic() == 0.0
    assert any("timeout" in note for note in hinted.value.__notes__)


def test_retry_stream_rejects_sync_idle_timeout() -> None:
    with pytest.raises(ValueError, match="idle_timeout"):

        @retry_stream(on=TimeoutError, idle_timeout=1.0, logger=False)
        def stream() -> list[int]:
            yield 1


def test_retry_stream_requires_generator() -> None:
    with pytest.raises(TypeError, match="generator"):

        @retry_stream(on=RuntimeError, logger=False)
        def not_a_stream() -> int:
            return 1


@pytest.mark.asyncio
async def test_retry_aiter_resumes_and_honors_idle_timeout() -> None:
    opens: list[str | None] = []

    async def open_stream(checkpoint: str | None) -> object:
        opens.append(checkpoint)
        if checkpoint is None:
            yield "Hel"
            await asyncio.sleep(0.05)
            yield "late"
            return
        yield "lo"

    with fast_retries():
        items = [
            item
            async for item in retry_aiter(
                open_stream,
                on=TimeoutError,
                checkpoint=TextCheckpoint(),
                idle_timeout=0.01,
                attempts=3,
                timeout=5,
                logger=False,
                jitter="none",
                base=0,
            )
        ]
    assert items == ["Hel", "lo"]
    assert opens == [None, "Hel"]


@pytest.mark.asyncio
async def test_retry_stream_async_decorator() -> None:
    @retry_stream(
        on=ConnectionError,
        checkpoint=lambda item: item,
        attempts=3,
        timeout=5,
        logger=False,
        jitter="none",
        base=0,
    )
    async def stream_tokens(checkpoint: str | None = None) -> object:
        if checkpoint is None:
            yield "a"
            raise ConnectionError("dropped")
        yield "b"

    with fast_retries():
        items = [item async for item in stream_tokens()]
    assert items == ["a", "b"]


@pytest.mark.asyncio
async def test_async_stream_cancellation_propagates() -> None:
    started = asyncio.Event()

    async def open_stream(checkpoint: object) -> object:
        started.set()
        await asyncio.sleep(10)
        yield "nope"

    task = asyncio.create_task(
        anext(
            retry_aiter(
                open_stream,
                on=ConnectionError,
                attempts=3,
                timeout=30,
                logger=False,
            )
        )
    )
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


@pytest.mark.asyncio
async def test_retry_rejects_async_generator_functions() -> None:
    with pytest.raises(TypeError, match="retry_stream"):

        @retry(on=RuntimeError, logger=False)
        async def stream() -> object:
            yield 1
