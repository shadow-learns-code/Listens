"""Small, dependency-light retry, circuit-breaker and Redis-lock primitives."""
import random
import threading
import time
import uuid
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Iterator

from redis import Redis


class CircuitOpenError(RuntimeError):
    pass


class CircuitBreaker:
    def __init__(self, *, failure_threshold: int = 5, reset_timeout: float = 30.0):
        self.failure_threshold = failure_threshold
        self.reset_timeout = reset_timeout
        self.failures = 0
        self.opened_at: float | None = None
        self._lock = threading.Lock()

    def call(self, func: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        with self._lock:
            if self.opened_at is not None:
                if time.monotonic() - self.opened_at < self.reset_timeout:
                    raise CircuitOpenError("circuit is open")
                self.opened_at = None
                self.failures = 0
        try:
            result = func(*args, **kwargs)
        except Exception:
            with self._lock:
                self.failures += 1
                if self.failures >= self.failure_threshold:
                    self.opened_at = time.monotonic()
            raise
        with self._lock:
            self.failures = 0
            self.opened_at = None
        return result


@dataclass(frozen=True)
class RetryPolicy:
    max_attempts: int = 3
    initial_delay: float = 0.25
    max_delay: float = 4.0
    jitter: float = 0.2

    def call(self, func: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        delay = self.initial_delay
        for attempt in range(1, self.max_attempts + 1):
            try:
                return func(*args, **kwargs)
            except Exception:
                if attempt == self.max_attempts:
                    raise
                time.sleep(delay + random.random() * self.jitter)
                delay = min(delay * 2, self.max_delay)
        raise AssertionError("unreachable")


@contextmanager
def redis_lock(r: Redis, key: str, *, ttl_seconds: int = 30) -> Iterator[bool]:
    """Acquire a best-effort distributed lock; releases with a compare-and-delete Lua script."""
    token = uuid.uuid4().hex
    acquired = bool(r.set(f"lock:{key}", token, nx=True, ex=ttl_seconds))
    try:
        yield acquired
    finally:
        if acquired:
            r.eval(
                "if redis.call('get', KEYS[1]) == ARGV[1] then "
                "return redis.call('del', KEYS[1]) else return 0 end",
                1,
                f"lock:{key}",
                token,
            )
