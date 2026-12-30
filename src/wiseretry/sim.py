"""Discrete-event retry-storm simulator."""

from __future__ import annotations

import heapq
import random
from dataclasses import dataclass, field

from wiseretry._backoff import JitterMode, compute_backoff


@dataclass(frozen=True)
class Scenario:
    """Failure scenario for a fleet of clients."""

    clients: int = 40
    error_rate: float = 0.05
    duration: float = 12.0
    latency: float = 0.05
    spike_latency: float = 0.05
    spike_error_rate: float | None = 1.0
    spike_start: float = 3.0
    spike_duration: float = 3.0
    request_interval: float = 0.2
    seed: int = 0
    bucket_seconds: float = 0.1


@dataclass(frozen=True)
class SimPolicy:
    """Retry policy evaluated by the simulator."""

    attempts: int = 5
    timeout: float = 20.0
    base: float = 0.1
    max_delay: float = 8.0
    jitter: JitterMode = "full"
    budget_ratio: float | None = None
    budget_floor_per_second: float = 1.0


@dataclass(frozen=True)
class SimResult:
    """Aggregate outcome of one simulation run."""

    peak_amplification: float
    p99_latency: float
    success_rate: float
    total_attempts: int
    total_calls: int
    successful_calls: int
    policy_name: str = "custom"
    attempts_per_bucket: tuple[int, ...] = field(default_factory=tuple)


@dataclass(order=True)
class _Event:
    time: float
    seq: int
    kind: str = field(compare=False)
    client_id: int = field(compare=False)
    call_id: int = field(compare=False)
    attempt: int = field(compare=False)
    call_started: float = field(compare=False)


def simulate(
    scenario: Scenario | None = None,
    policy: SimPolicy | None = None,
    *,
    policy_name: str = "custom",
) -> SimResult:
    """Run one discrete-event simulation and return traffic statistics."""
    scenario = scenario or Scenario()
    policy = policy or SimPolicy()
    _validate(scenario, policy)

    rng = random.Random(scenario.seed)
    budget = None
    if policy.budget_ratio is not None:
        budget = _SimBudget(
            ratio=policy.budget_ratio,
            floor_per_second=policy.budget_floor_per_second,
        )

    events: list[_Event] = []
    seq = 0
    next_call_id = 0
    for client_id in range(scenario.clients):
        # Stagger starts so the opening wave is not mistaken for a retry storm.
        start_at = (client_id / scenario.clients) * scenario.request_interval
        heapq.heappush(
            events,
            _Event(start_at, seq, "start", client_id, next_call_id, 1, start_at),
        )
        seq += 1
        next_call_id += 1

    attempt_times: list[float] = []
    call_latencies: list[float] = []
    total_calls = 0
    successful_calls = 0
    finished_calls = 0

    while events:
        event = heapq.heappop(events)
        if event.time > scenario.duration:
            break

        if event.kind == "start":
            if event.attempt == 1:
                total_calls += 1
                if budget is not None:
                    budget.record_call(event.time)
            attempt_times.append(event.time)
            latency = _latency_at(scenario, event.time)
            heapq.heappush(
                events,
                _Event(
                    event.time + latency,
                    seq,
                    "finish",
                    event.client_id,
                    event.call_id,
                    event.attempt,
                    event.call_started if event.attempt > 1 else event.time,
                ),
            )
            seq += 1
            continue

        # finish
        failed = rng.random() < _error_rate_at(scenario, event.time)
        call_started = event.call_started
        elapsed = event.time - call_started
        if not failed:
            successful_calls += 1
            finished_calls += 1
            call_latencies.append(elapsed)
            seq = _schedule_next_call(
                events,
                seq,
                scenario,
                event,
                next_call_id,
            )
            next_call_id += 1
            continue

        can_retry = event.attempt < policy.attempts and elapsed < policy.timeout
        wait = 0.0
        if can_retry:
            wait = compute_backoff(
                event.attempt - 1,
                base=policy.base,
                max_delay=policy.max_delay,
                jitter=policy.jitter,
                rng=rng,
            )
            too_late = elapsed + wait >= policy.timeout
            if too_late:
                can_retry = False
            else:
                can_retry = budget is None or budget.allow_retry(event.time)

        if can_retry:
            heapq.heappush(
                events,
                _Event(
                    event.time + wait,
                    seq,
                    "start",
                    event.client_id,
                    event.call_id,
                    event.attempt + 1,
                    call_started,
                ),
            )
            seq += 1
            continue

        finished_calls += 1
        call_latencies.append(elapsed)
        seq = _schedule_next_call(
            events,
            seq,
            scenario,
            event,
            next_call_id,
        )
        next_call_id += 1

    buckets = _bucketize(attempt_times, scenario.duration, scenario.bucket_seconds)
    peak = max(buckets) if buckets else 0
    baseline = _healthy_rate(buckets, scenario)
    amplification = (peak / scenario.bucket_seconds) / baseline if baseline else 0.0
    success_rate = successful_calls / finished_calls if finished_calls else 0.0
    return SimResult(
        peak_amplification=amplification,
        p99_latency=_percentile(call_latencies, 0.99),
        success_rate=success_rate,
        total_attempts=len(attempt_times),
        total_calls=total_calls,
        successful_calls=successful_calls,
        policy_name=policy_name,
        attempts_per_bucket=tuple(buckets),
    )


def compare(
    scenario: Scenario | None = None,
    policy: SimPolicy | None = None,
) -> dict[str, SimResult]:
    """Compare no jitter, full jitter, and full jitter with a retry budget.

    The comparison uses a synchronized failure: every client sees the error
    at the same instant, which is the retry-storm case jitter is meant to
    break up.
    """
    scenario = scenario or Scenario()
    policy = policy or SimPolicy()
    storm = StormScenario(
        clients=scenario.clients,
        attempts=policy.attempts,
        timeout=policy.timeout,
        base=max(policy.base, 0.25),
        max_delay=max(policy.max_delay, 1.0),
        seed=scenario.seed,
        budget_ratio=0.1 if policy.budget_ratio is None else policy.budget_ratio,
        budget_floor=max(
            policy.budget_floor_per_second,
            scenario.clients / 10,
        ),
    )
    return {
        "none": simulate_storm(
            storm, jitter="none", budget_ratio=None, policy_name="none"
        ),
        "full": simulate_storm(
            storm, jitter="full", budget_ratio=None, policy_name="full"
        ),
        "budget": simulate_storm(
            storm,
            jitter="full",
            budget_ratio=storm.budget_ratio,
            policy_name="budget",
        ),
    }


@dataclass(frozen=True)
class StormScenario:
    """Synchronized failure used by ``compare``."""

    clients: int = 40
    attempts: int = 5
    timeout: float = 8.0
    base: float = 0.25
    max_delay: float = 1.0
    recover_after: float = 0.01

    bucket_seconds: float = 0.05
    duration: float = 8.0
    seed: int = 0
    budget_ratio: float = 0.1
    budget_floor: float = 4.0


def simulate_storm(
    scenario: StormScenario | None = None,
    *,
    jitter: JitterMode = "full",
    budget_ratio: float | None = None,
    policy_name: str = "custom",
) -> SimResult:
    """Simulate every client failing at t=0, then retrying."""
    scenario = scenario or StormScenario()
    if scenario.clients < 1:
        raise ValueError("clients must be >= 1")
    rng = random.Random(scenario.seed)
    budget = None
    if budget_ratio is not None:
        budget = _SimBudget(
            ratio=budget_ratio,
            floor_per_second=scenario.budget_floor,
        )
        for _ in range(scenario.clients):
            budget.record_call(0.0)

    events: list[tuple[float, int, int, int, float]] = []
    seq = 0
    for client_id in range(scenario.clients):
        heapq.heappush(events, (0.0, seq, client_id, 1, 0.0))
        seq += 1

    attempt_times: list[float] = []
    call_latencies: list[float] = []
    successful_calls = 0
    finished_calls = 0

    while events:
        now, _seq, client_id, attempt, started = heapq.heappop(events)
        if now > scenario.duration or now - started > scenario.timeout:
            finished_calls += 1
            call_latencies.append(min(now, scenario.duration) - started)
            continue
        attempt_times.append(now)
        # The dependency recovers after a short blip. Early attempts fail.
        failed = now < scenario.recover_after
        if not failed:
            successful_calls += 1
            finished_calls += 1
            call_latencies.append(now - started)
            continue

        elapsed = now - started
        can_retry = attempt < scenario.attempts and elapsed < scenario.timeout
        wait = 0.0
        if can_retry:
            wait = compute_backoff(
                attempt - 1,
                base=scenario.base,
                max_delay=scenario.max_delay,
                jitter=jitter,
                rng=rng,
            )
            too_late = elapsed + wait >= scenario.timeout
            can_retry = (
                False if too_late else (budget is None or budget.allow_retry(now))
            )
        if can_retry:
            heapq.heappush(events, (now + wait, seq, client_id, attempt + 1, started))
            seq += 1
            continue
        finished_calls += 1
        call_latencies.append(elapsed)

    buckets = _bucketize(attempt_times, scenario.duration, scenario.bucket_seconds)
    # Ignore the opening synchronized failure; the storm is the retry wave.
    retry_buckets = buckets[1:] or buckets
    peak = max(retry_buckets) if retry_buckets else 0
    # Spread retries over one base interval: clients * bucket / base.
    spread = scenario.clients * scenario.bucket_seconds / scenario.base
    amplification = peak / spread if spread else 0.0
    success_rate = successful_calls / scenario.clients if scenario.clients else 0.0
    return SimResult(
        peak_amplification=amplification,
        p99_latency=_percentile(call_latencies, 0.99),
        success_rate=success_rate,
        total_attempts=len(attempt_times),
        total_calls=scenario.clients,
        successful_calls=successful_calls,
        policy_name=policy_name,
        attempts_per_bucket=tuple(buckets),
    )


def assert_amplification_below(result: SimResult, bound: float = 1.5) -> None:
    """Raise AssertionError when peak load amplification exceeds ``bound``."""
    if result.peak_amplification > bound:
        raise AssertionError(
            f"peak amplification {result.peak_amplification:.2f}x exceeds {bound:.2f}x"
        )


class _SimBudget:
    """Time-aware budget for the simulator clock, not wall time."""

    def __init__(
        self,
        ratio: float,
        floor_per_second: float,
        window_seconds: float = 10.0,
    ) -> None:
        self.ratio = ratio
        self.floor_per_second = floor_per_second
        self.window_seconds = window_seconds
        self._calls: list[float] = []
        self._retries: list[float] = []

    def record_call(self, now: float) -> None:
        self._prune(now)
        self._calls.append(now)

    def allow_retry(self, now: float) -> bool:
        self._prune(now)
        allowed = max(
            self.ratio * len(self._calls),
            self.floor_per_second * self.window_seconds,
        )
        if len(self._retries) + 1 > allowed:
            return False
        self._retries.append(now)
        return True

    def _prune(self, now: float) -> None:
        cutoff = now - self.window_seconds
        self._calls = [stamp for stamp in self._calls if stamp >= cutoff]
        self._retries = [stamp for stamp in self._retries if stamp >= cutoff]


def _schedule_next_call(
    events: list[_Event],
    seq: int,
    scenario: Scenario,
    event: _Event,
    next_call_id: int,
) -> int:
    next_start = event.time + scenario.request_interval
    if next_start <= scenario.duration:
        heapq.heappush(
            events,
            _Event(
                next_start,
                seq,
                "start",
                event.client_id,
                next_call_id,
                1,
                next_start,
            ),
        )
        return seq + 1
    return seq


def _latency_at(scenario: Scenario, now: float) -> float:
    if scenario.spike_start <= now < scenario.spike_start + scenario.spike_duration:
        return scenario.spike_latency
    return scenario.latency


def _error_rate_at(scenario: Scenario, now: float) -> float:
    if (
        scenario.spike_error_rate is not None
        and scenario.spike_start <= now < scenario.spike_start + scenario.spike_duration
    ):
        return scenario.spike_error_rate
    return scenario.error_rate


def _bucketize(times: list[float], duration: float, bucket_seconds: float) -> list[int]:
    if bucket_seconds <= 0:
        raise ValueError("bucket_seconds must be > 0")
    count = max(1, int(duration / bucket_seconds) + 1)
    buckets = [0] * count
    for stamp in times:
        index = min(count - 1, int(stamp / bucket_seconds))
        buckets[index] += 1
    return buckets


def _baseline_rate(scenario: Scenario) -> float:
    cycle = scenario.latency + scenario.request_interval
    if cycle <= 0:
        return float(scenario.clients)
    return scenario.clients / cycle


def _healthy_rate(buckets: list[int], scenario: Scenario) -> float:
    """Return the healthy attempt rate used as the amplification baseline."""
    if scenario.bucket_seconds <= 0:
        raise ValueError("bucket_seconds must be > 0")
    if scenario.spike_error_rate is not None and scenario.spike_start > 0:
        end = max(1, int(scenario.spike_start / scenario.bucket_seconds))
        window = buckets[:end]
    else:
        window = buckets
    sample = window[1:] or window
    if not sample:
        return _baseline_rate(scenario)
    ordered = sorted(sample)
    median = ordered[len(ordered) // 2]
    rate = median / scenario.bucket_seconds
    if rate <= 0:
        return _baseline_rate(scenario)
    return rate


def _percentile(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round(q * (len(ordered) - 1))))
    return ordered[index]


def _validate(scenario: Scenario, policy: SimPolicy) -> None:
    if scenario.clients < 1:
        raise ValueError("clients must be >= 1")
    if not 0 <= scenario.error_rate <= 1:
        raise ValueError("error_rate must be between 0 and 1")
    if scenario.duration <= 0:
        raise ValueError("duration must be > 0")
    if policy.attempts < 1:
        raise ValueError("attempts must be >= 1")
