# wiseretry

Budget-aware retries for Python.

`wiseretry` retries flaky calls with full jitter, honors HTTP `Retry-After`, stops on a real wall-clock deadline, and caps retry traffic with a process-wide budget. It is a small standard-library package for sync and async code.

```bash
pip install wiseretry
```

## See the retry storm before you ship

Guessing `attempts=5` is how retry storms start. `python -m wiseretry simulate --compare` fails every client at the same instant, then retries with no jitter, full jitter, and full jitter plus a retry budget:

```text
$ python -m wiseretry simulate --compare
policy                peak load  attempts  success
no jitter                 5.00x        80  100.0%
full jitter               1.50x        82  100.0%
full jitter+budget        1.50x        80   97.5%
```

No jitter lines every client up on the same retry instant: **5.00x** peak load. Full jitter spreads that wave to **1.50x**. The budget keeps retry volume from growing when failures persist.

```python
from wiseretry.sim import Scenario, assert_amplification_below, simulate

result = simulate(Scenario(clients=40, duration=12))
assert_amplification_below(result, bound=3.0)
```

## Why this exists

Retries help when a failure is brief. They hurt when every client retries at once, ignores `429 Retry-After`, or keeps trying after the caller has already run out of time.

`wiseretry` makes the safe behavior the default:

- Full jitter so clients do not wake together
- A hard timeout instead of blind attempt counts alone
- `Retry-After` parsing for delay-seconds and HTTP-dates
- Clock-skew-safe waits when the response includes `Date`
- Fail-fast when the next wait would exceed the remaining timeout or deadline
- A retry budget so an outage does not multiply traffic
- Sync and async with the same decorator

## Quick start

```python
from wiseretry import retry

@retry(on=(TimeoutError, ConnectionError), attempts=5, timeout=20.0)
def call_model(prompt: str) -> str:
    ...
```

`on` is required. Infinite retries are not the default. When retrying stops, the original exception is raised with a note such as `wiseretry stopped: timeout`.

## HTTP 429 and Retry-After

```python
import httpx
from wiseretry import retry
from wiseretry.http import is_retryable_http_exception

@retry(on=is_retryable_http_exception, attempts=4, timeout=15.0)
def fetch(url: str) -> httpx.Response:
    response = httpx.get(url)
    response.raise_for_status()
    return response
```

If the exception carries `retry_after`, or a `response.headers["Retry-After"]` value, `wiseretry` waits at least that long. Delay-seconds and HTTP-dates are both accepted. When `Retry-After` is a date and the response also has `Date`, the wait is `Retry-After - Date`, so a skewed client clock does not retry too early.

**Fail-fast rule:** if `Retry-After` or the computed backoff is longer than the remaining `timeout` or ambient `deadline`, `wiseretry` stops immediately. It does not sleep until the clock expires and then fail anyway.

Do not retry non-idempotent writes unless you know the operation is safe to repeat.

## Budgets and deadlines

A per-call attempt limit still lets every request retry during an outage. A `RetryBudget` caps retries as a fraction of recent traffic. Share one budget per downstream dependency.

```python
from wiseretry import RetryBudget, deadline, retry

api_budget = RetryBudget(ratio=0.1)  # retries stay near 10% of calls

@retry(on=ConnectionError, attempts=4, timeout=10.0, budget=api_budget)
def get_user(user_id: str) -> dict:
    ...

with deadline(5.0):
    get_user("42")  # nested retries share the remaining 5 seconds
```

Nested deadlines only shorten the budget. `time_remaining()` returns the seconds left, or `None` outside a deadline.

The same decorator works on `async def`. `asyncio.CancelledError` is never retried.

## Defaults

| Option | Default | Meaning |
| --- | --- | --- |
| `on` | required | Exception type, tuple, or predicate |
| `attempts` | `5` | Maximum tries, including the first call |
| `timeout` | `30.0` | Wall-clock seconds for this call |
| `base` | `0.1` | Initial backoff ceiling in seconds |
| `max_delay` | `8.0` | Maximum backoff ceiling |
| `jitter` | `"full"` | `uniform(0, cap)` |
| `max_retry_after` | `60.0` | Cap on a server-specified wait |
| `budget` | `None` | Optional shared `RetryBudget` |

Backoff for retry `n` (0-indexed) is `min(max_delay, base * 2**n)`, then full jitter unless you pass `jitter="none"`.

## Testing

```python
from wiseretry.testing import fake_clock, fast_retries

with fake_clock() as clock, fast_retries():
    call_model("hello")  # sleeps advance virtual time and do not wait
```

`fast_retries()` skips sleeps. Deadlines follow the active clock. Use `fake_clock()` for tight timeout tests so a slow CI runner cannot expire a razor-thin real-time budget.

## Runtime retry config

```python
from wiseretry import retry_call

retry_call(fetch, url, on=TimeoutError, attempts=3, timeout=8.0)
```

Use `retry_call_async` for coroutine functions.

## Install and support

- Python 3.11+
- No runtime dependencies
- Typed (`py.typed`)

## Roadmap

Later extras, not in 0.1.0:

- Mid-stream checkpointed retry for generators
- Trio / AnyIO
- OpenTelemetry hooks

## Contributing

See [CONTRIBUTING.md](https://github.com/Tejabhishek/wiseretry/blob/main/CONTRIBUTING.md). Please read the [code of conduct](https://github.com/Tejabhishek/wiseretry/blob/main/CODE_OF_CONDUCT.md).

## License

MIT. See [LICENSE](https://github.com/Tejabhishek/wiseretry/blob/main/LICENSE).
