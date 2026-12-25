import os
from dataclasses import dataclass, field


def _origins() -> frozenset[str]:
    raw = os.getenv("SITE_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173")
    return frozenset(origin.strip().rstrip("/") for origin in raw.split(",") if origin.strip())


@dataclass(frozen=True)
class ApiSettings:
    # Pages allowed to open the websocket and to create keys from a browser.
    site_origins: frozenset[str] = field(default_factory=_origins)
    # The address to put in links. The first of SITE_ORIGINS.
    site: str = field(default_factory=lambda: os.getenv("SITE_ORIGINS", "http://127.0.0.1:5173").split(",")[0].strip().rstrip("/"))
    # When set, creating a key needs a solved Cloudflare Turnstile challenge.
    turnstile_secret: str = field(default_factory=lambda: os.getenv("TURNSTILE_SECRET", ""))

    anonymous_per_minute: int = 60
    key_per_minute: int = 600
    burst: int = 30
    keys_per_day: int = 3

    anonymous_streams: int = 3
    key_streams: int = 10
    total_streams: int = 500
    stream_queue: int = 256
    stream_max_seconds: float = 6 * 3600
    heartbeat_seconds: float = 15
    replay_limit: int = 1000
