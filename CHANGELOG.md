# Changelog

All notable changes to this project will be documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project uses [Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.2.0] - 2026-12-30

### Added

- Checkpointed mid-stream retry for sync and async generators (`retry_iter`, `retry_aiter`, `@retry_stream`)
- `TextCheckpoint`, `continue_prompt`, identity-based dedup, and async `idle_timeout` for LLM token streams
- `@retry` now rejects generator functions and points to the stream helpers
- Examples for LLM stream resume and paginated row resume
- README use cases, CI badge, and an updated demo covering stream resume, 429, and model timeouts
- Notes on which operations are safe to retry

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

[Unreleased]: https://github.com/Tejabhishek/wiseretry/compare/v0.2.0...HEAD
[0.2.0]: https://github.com/Tejabhishek/wiseretry/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/Tejabhishek/wiseretry/releases/tag/v0.1.0
