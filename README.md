# wiseretry

[![CI](https://github.com/Tejabhishek/wiseretry/actions/workflows/ci.yml/badge.svg)](https://github.com/Tejabhishek/wiseretry/actions/workflows/ci.yml)
[![PyPI version](https://img.shields.io/pypi/v/wiseretry.svg?logo=pypi&logoColor=white)](https://pypi.org/project/wiseretry/)
[![Python versions](https://img.shields.io/pypi/pyversions/wiseretry.svg?logo=python&logoColor=white)](https://pypi.org/project/wiseretry/)
[![License: MIT](https://img.shields.io/github/license/Tejabhishek/wiseretry.svg)](https://github.com/Tejabhishek/wiseretry/blob/main/LICENSE)
[![Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://github.com/astral-sh/ruff)
[![Dependencies: 0](https://img.shields.io/badge/dependencies-0-brightgreen.svg)](https://github.com/Tejabhishek/wiseretry/blob/main/pyproject.toml)

Budget-aware retries for Python.

`wiseretry` retries flaky calls with full jitter, honors HTTP `Retry-After`, stops on a real wall-clock deadline, and caps retry traffic with a process-wide budget. It is a small standard-library package for sync and async code, including LLM and agent workloads.

```bash
pip install wiseretry
```

![Retry storm comparison, LLM retries, HTTP 429, and stream resume](https://raw.githubusercontent.com/Tejabhishek/wiseretry/main/assets/demo.gif)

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

## LLM and agent calls

Model APIs fail the same way other HTTP dependencies fail: timeouts, `429` rate limits, and brief `5xx` blips. The expensive failure mode is a fleet of workers retrying together, ignoring `Retry-After`, and burning the user's remaining request time.

Create one budget per provider at process start. Give each user-facing request a deadline. Retry only the transient errors.

```python
from wiseretry import RetryBudget, deadline, retry

model_budget = RetryBudget(ratio=0.1)  # retries stay near 10% of model calls

@retry(
    on=(TimeoutError, ConnectionError),
    attempts=4,
    timeout=20.0,
    budget=model_budget,
)
def complete(prompt: str) -> str:
    response = client.responses.create(
        model="gpt-4.1-mini",
        input=prompt,
        timeout=8.0,
    )
    return response.output_text

with deadline(8.0):
    answer = complete("Summarize this support ticket")
```

A chat request that has 8 seconds left will not sleep through a 20-second backoff. Nested tool calls share that same remaining time. During a provider brownout, the budget keeps retries from multiplying traffic and spend.

```bash
python examples/llm_timeout.py
```

```text
retry 1: provider timeout
echo:hello
```

Retry timeouts, connection drops, `429`, and `5xx`. Do not retry `401` invalid keys, `400` bad prompts, or non-idempotent tool writes unless the operation is safe to repeat.

## Mid-stream resume

A normal retry starts the call over. That is wasteful for token streams, paginated APIs, and dataset shards: if the connection drops after 800 tokens, the user should keep those 800 tokens.

`retry_iter` reopens the stream from a checkpoint. `@retry` is for ordinary calls. Use `@retry_stream` or `retry_iter` for generators.

### LLM token stream

`TextCheckpoint` stores the text already shown. `continue_prompt` asks the model to continue without repeating that prefix. On async streams, `idle_timeout` treats a silent stall as a retryable `TimeoutError`.

```python
from wiseretry.stream import TextCheckpoint, continue_prompt, retry_iter

progress = TextCheckpoint()

def open_stream(prefix: str | None):
    prompt = continue_prompt("Summarize this ticket", prefix)
    yield from client.stream(prompt)

for token in retry_iter(
    open_stream,
    on=(TimeoutError, ConnectionError),
    checkpoint=progress,
    attempts=4,
    timeout=20.0,
):
    print(token, end="")
```

```bash
python examples/llm_stream.py
```

```text
retry 1: stream dropped after 'Hello'
Hello world
```

The user keeps `Hello`. The next attempt continues from that prefix instead of regenerating the whole answer.

### Paginated API or dataset shard

Checkpoint the last row id or cursor. Pass `identity=` so a resumed page does not yield the same record twice. The same pattern fits embedding batches, eval shards, and log tails.

```python
from wiseretry.stream import retry_iter

def open_rows(after_id: int | None):
    yield from api.list_rows(after_id=after_id)

rows = retry_iter(
    open_rows,
    on=ConnectionError,
    checkpoint=lambda row: row["id"],
    identity=lambda row: row["id"],
    attempts=4,
    timeout=30.0,
)
```

```bash
python examples/paginated.py
```

```text
retry 1: page dropped after id=2
['ada', 'alan', 'grace']
```

## Retry only safe operations

A retry repeats the whole call. That is safe when doing it twice has the same effect as doing it once.

Safe to retry:

- reading a user, listing models, embedding a prompt
- `GET` requests
- a completion that has not started a tool write

Unsafe unless the API is idempotent, usually with an idempotency key:

- charging a card, sending an email, creating an order
- agent tools that write: `refund`, `send_email`, `create_ticket`

If a write times out, the server may already have applied it. Retrying can do it twice. Retry the read. For a write, retry only when the operation is safe to repeat.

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

```bash
python examples/http_429.py
```

```text
retry 1: transient HTTP status 429, Retry-After 1s
ok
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

Later extras:

- Trio / AnyIO
- OpenTelemetry hooks

## Contributing

See [CONTRIBUTING.md](https://github.com/Tejabhishek/wiseretry/blob/main/CONTRIBUTING.md). Please read the [code of conduct](https://github.com/Tejabhishek/wiseretry/blob/main/CODE_OF_CONDUCT.md).

## License

MIT. See [LICENSE](https://github.com/Tejabhishek/wiseretry/blob/main/LICENSE).
