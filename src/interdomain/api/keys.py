"""API keys: idk_<id>_<secret>. Shown once, stored as a hash."""

import hashlib
import hmac
import re
import secrets
import time
from dataclasses import dataclass

PATTERN = re.compile(r"^idk_([0-9a-f]{12})_([A-Za-z0-9_-]{43})$")
CACHE_SECONDS = 30
CACHE_SIZE = 5_000


@dataclass(frozen=True)
class ApiKey:
    id: str
    label: str


def _digest(secret: str) -> bytes:
    # The secret is 256 random bits, so there is nothing to brute force and a
    # deliberately slow password hash would only cost us time.
    return hashlib.sha256(secret.encode()).digest()


class KeyStore:
    def __init__(self, pool):
        self.pool = pool
        self.cache: dict[str, tuple[float, ApiKey | None]] = {}

    def create(self, label: str) -> tuple[ApiKey, str]:
        key = ApiKey(secrets.token_hex(6), label)
        secret = secrets.token_urlsafe(32)

        with self.pool.connection() as conn:
            conn.execute(
                "INSERT INTO api_keys (id, secret_hash, label) VALUES (%s, %s, %s)",
                (key.id, _digest(secret), label),
            )

        return key, f"idk_{key.id}_{secret}"

    def check(self, token: str) -> ApiKey | None:
        cache_key = hashlib.sha256(token.encode()).hexdigest()
        cached = self.cache.get(cache_key)

        if cached and time.monotonic() - cached[0] < CACHE_SECONDS:
            return cached[1]

        key = self._lookup(token)

        if len(self.cache) >= CACHE_SIZE:
            self.cache.clear()

        self.cache[cache_key] = (time.monotonic(), key)
        return key

    def _lookup(self, token: str) -> ApiKey | None:
        match = PATTERN.match(token)

        if match is None:
            return None

        key_id, secret = match.groups()

        with self.pool.connection() as conn:
            row = conn.execute(
                "SELECT secret_hash, label FROM api_keys WHERE id = %s AND revoked_at IS NULL",
                (key_id,),
            ).fetchone()

            if row is None or not hmac.compare_digest(bytes(row[0]), _digest(secret)):
                return None

            conn.execute(
                "UPDATE api_keys SET last_used_on = CURRENT_DATE "
                "WHERE id = %s AND last_used_on IS DISTINCT FROM CURRENT_DATE",
                (key_id,),
            )

        return ApiKey(key_id, row[1])

    def revoke(self, key: ApiKey) -> None:
        with self.pool.connection() as conn:
            conn.execute("UPDATE api_keys SET revoked_at = NOW() WHERE id = %s", (key.id,))

        self.cache.clear()
