"""Rate and connection limits, kept in memory.

One API process serves the site, so shared storage would only add a way to
fail. If that changes, this is the file to move to Redis.
"""

import ipaddress
import time
from collections import Counter, OrderedDict
from collections.abc import Callable


def client_bucket(address: str) -> str:
    """Who to count against: an IPv4 address, or an IPv6 /64, since one
    customer usually holds a whole /64."""
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return "unknown"

    if ip.version == 6:
        if ip.ipv4_mapped:
            return str(ip.ipv4_mapped)

        return str(ipaddress.ip_network((ip, 64), strict=False))

    return str(ip)


class RateLimiter:
    """Token buckets. The number of buckets is capped, oldest out first."""

    def __init__(self, max_buckets: int = 50_000, clock: Callable[[], float] = time.monotonic):
        self.max_buckets = max_buckets
        self.clock = clock
        self.buckets: OrderedDict[str, tuple[float, float]] = OrderedDict()

    def take(self, key: str, per_second: float, burst: float) -> float:
        """0 when allowed, otherwise the seconds until it would be."""
        now = self.clock()
        tokens, updated = self.buckets.pop(key, (burst, now))
        tokens = min(burst, tokens + (now - updated) * per_second)
        wait = 0.0 if tokens >= 1 else (1 - tokens) / per_second
        self.buckets[key] = (tokens - 1 if not wait else tokens, now)

        while len(self.buckets) > self.max_buckets:
            self.buckets.popitem(last=False)

        return wait


class ConnectionLimiter:
    def __init__(self, total: int):
        self.total = total
        self.open: Counter[str] = Counter()

    def acquire(self, key: str, limit: int) -> bool:
        if self.open[key] >= limit or self.open.total() >= self.total:
            if not self.open[key]:
                del self.open[key]
            return False

        self.open[key] += 1
        return True

    def release(self, key: str) -> None:
        self.open[key] -= 1

        if self.open[key] <= 0:
            del self.open[key]
