from interdomain.api.limits import ConnectionLimiter, RateLimiter, client_bucket, client_site


def test_ipv6_neighbours_share_a_bucket():
    assert client_bucket("2001:db8:1:2::1") == client_bucket("2001:db8:1:2:ffff::9")
    assert client_bucket("2001:db8:1:3::1") != client_bucket("2001:db8:1:2::1")
    assert client_bucket("::ffff:192.0.2.1") == client_bucket("192.0.2.1")
    assert client_bucket("nonsense") == "unknown"


def test_bucket_drains_and_refills():
    now = [0.0]
    limiter = RateLimiter(clock=lambda: now[0])
    assert [limiter.take("a", 1, 3) for _ in range(3)] == [0, 0, 0]
    assert limiter.take("a", 1, 3) == 1.0
    assert limiter.take("b", 1, 3) == 0
    now[0] = 1.0
    assert limiter.take("a", 1, 3) == 0
    assert limiter.take("a", 1, 3) > 0


def test_buckets_are_bounded():
    limiter = RateLimiter(max_buckets=10)
    for n in range(1000):
        limiter.take(str(n), 1, 1)
    assert len(limiter.buckets) == 10


def test_connections_are_counted_and_released():
    limiter = ConnectionLimiter(total=3)
    assert limiter.acquire("a", 2) and limiter.acquire("a", 2)
    assert not limiter.acquire("a", 2)
    assert limiter.acquire("b", 2)
    assert not limiter.acquire("c", 2)
    limiter.release("a")
    assert limiter.acquire("c", 2)
    assert "a" in limiter.open and limiter.open.total() == 3


def test_an_ipv6_site_is_one_customer():
    assert client_site("2001:db8:1:2::1") == client_site("2001:db8:1:ffff::1") != client_site("2001:db8:2::1")
    assert client_site("192.0.2.1") is None and client_site("::ffff:192.0.2.1") is None
