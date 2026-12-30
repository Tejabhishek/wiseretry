# Changelog

All notable changes to this project will be documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project uses [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added

- Checkpointed mid-stream retry for sync and async generators
- `TextCheckpoint`, `continue_prompt`, and async `idle_timeout` for LLM token streams
- `examples/llm_stream.py` resumes a dropped model stream from the text already received
- `examples/paginated.py` resumes a dropped page from the last row id
- Demo recording and README use cases cover stream resume
- LLM/agent usage example in the README and `examples/llm_timeout.py`
- Demo recording covers the simulator and a real retry of a model timeout
- `examples/http_429.py` prints the 429 retry and `Retry-After` wait
- README notes on CI status and which operations are safe to retry

## [0.1.0] - 2026-12-29

### Added

- `@retry` decorator for sync and async callables
- Full jitter exponential backoff
- Wall-clock `timeout` and ambient `deadline()` propagation
- Process-wide `RetryBudget`
- HTTP `Retry-After` parsing for delay-seconds and HTTP-dates, including `Date`-based clock-skew handling
- Duck-typed HTTP helpers in `wiseretry.http`
- `wiseretry.testing.fast_retries` for unit tests
- Retry-storm simulator, comparison helper, and `python -m wiseretry simulate`
- Fail-fast when `Retry-After` or backoff exceeds the remaining timeout or deadline
- `wiseretry.testing.fake_clock` for deterministic timeout tests
