"""Reliability hooks for the lab's streaming gateway."""
from __future__ import annotations

import random
import threading
import time

CONFIG = {
    "primary_model": "main-large",
    "fallback_model": "fallback-small",
    "max_attempts": 2,
    "request_timeout_s": 0.65,
    "max_inflight": 10,
    "tenant_rate_per_s": 10.0,
    "tenant_burst": 12,
    "breaker_failure_threshold": 4,
    "breaker_reset_s": 2.0,
}

RETRYABLE_STATUSES = {502, 503, 504}
BACKOFF_BASE_S = 0.04
BACKOFF_CAP_S = 0.2


def backoff_delay(attempt: int, retry_after_s: float | None, rng: random.Random) -> float:
    """Use capped exponential full jitter, with Retry-After as a minimum."""
    exponent = min(max(attempt - 1, 0), 3)
    window = min(BACKOFF_CAP_S, BACKOFF_BASE_S * 2 ** exponent)
    return max(0.0, retry_after_s or 0.0) + rng.uniform(0.0, window)


def is_retryable(status: int) -> bool:
    # The mock's Retry-After is at least one second, beyond the TTFT budget.
    return status in RETRYABLE_STATUSES


class CircuitBreaker:
    """Open on consecutive failures and admit one probe after the cooldown."""

    def __init__(self, failure_threshold: int, reset_s: float):
        self.failure_threshold = failure_threshold
        self.reset_s = reset_s
        self.state = "closed"
        self._failures = 0
        self._retry_at = 0.0
        self._generation = 0
        self._lock = threading.Lock()
        self._caller = threading.local()

    def allow(self) -> bool:
        with self._lock:
            if self.state == "half-open":
                return False
            if self.state == "open":
                if now() < self._retry_at:
                    return False
                self.state = "half-open"
            self._caller.generation = self._generation
            return True

    def record(self, success: bool) -> None:
        with self._lock:
            # The gateway checks allow once per model, then records each attempt.
            # Results from requests admitted before a trip must not resolve a probe.
            if getattr(self._caller, "generation", None) != self._generation:
                return
            if success:
                self._failures = 0
                self.state = "closed"
                return

            self._failures += 1
            if self.state == "half-open" or self._failures >= self.failure_threshold:
                self.state = "open"
                self._retry_at = now() + self.reset_s
                self._generation += 1


class TokenBucket:
    """Spend one token per admitted request using a monotonic clock."""

    def __init__(self, rate_per_s: float, burst: int):
        self.rate_per_s = rate_per_s
        self.burst = burst
        self._tokens = float(burst)
        self._updated_at = now()
        self._lock = threading.Lock()

    def allow(self) -> bool:
        with self._lock:
            current = now()
            self._tokens = min(
                self.burst, self._tokens + (current - self._updated_at) * self.rate_per_s
            )
            self._updated_at = current
            if self._tokens < 1.0:
                return False
            self._tokens -= 1.0
            return True


def should_shed(inflight: int, recent_p95_ttft_ms: float | None) -> bool:
    return inflight >= CONFIG["max_inflight"]


def now() -> float:
    return time.monotonic()
