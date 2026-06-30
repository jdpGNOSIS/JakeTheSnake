import logging
import random
import threading
import time
from collections import defaultdict

LOG = logging.getLogger("JakeTheSnake")


class RateLimiter:
    """Thread-safe token bucket rate limiter."""

    def __init__(self, rate=0.3, burst=3):
        self.rate = rate
        self.burst = burst
        self.tokens = burst
        self.last_refill = time.monotonic()
        self._lock = threading.Lock()

    def acquire(self, block=True):
        for _ in range(600):
            with self._lock:
                self._refill()
                if self.tokens >= 1:
                    self.tokens -= 1
                    return True
            if not block:
                return False
            time.sleep(0.1)
        return False

    def _refill(self):
        now = time.monotonic()
        elapsed = now - self.last_refill
        self.tokens = min(self.burst, self.tokens + elapsed * self.rate)
        self.last_refill = now


mailtm_limiter = RateLimiter(rate=0.3, burst=3)


class APIRateLimiter:
    """Per-IP token bucket rate limiter for Flask endpoints."""

    def __init__(self, rate=20, burst=30):
        self.rate = rate
        self.burst = burst
        self._buckets = defaultdict(lambda: [time.monotonic(), burst])
        self._lock = threading.Lock()

    def allow(self, key):
        with self._lock:
            now = time.monotonic()
            last_refill, tokens = self._buckets[key]
            elapsed = now - last_refill
            tokens = min(self.burst, tokens + elapsed * self.rate)
            if tokens >= 1:
                tokens -= 1
                self._buckets[key] = [now, tokens]
                return True
            return False

    def cleanup(self, max_age=3600):
        with self._lock:
            now = time.monotonic()
            stale = [k for k, v in self._buckets.items() if now - v[0] > max_age]
            for k in stale:
                del self._buckets[k]

    @property
    def size(self):
        return len(self._buckets)


api_limiter = APIRateLimiter()
