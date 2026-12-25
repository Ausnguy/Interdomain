"""The live feed: one Postgres listener, fanned out to every client."""

import asyncio
import ipaddress
import json
import threading
import time
from dataclasses import dataclass, field

import psycopg
from pydantic import BaseModel, ConfigDict, Field, field_validator

from interdomain.storage.events import EVENT_CHANNEL, PULSE_CHANNEL, SEVERITY

KINDS = ("visibility_loss", "origin_change", "flapping")


class Filter(BaseModel):
    """What a client wants. Empty lists mean everything; different fields
    must all match."""

    model_config = ConfigDict(extra="forbid")

    kinds: list[str] = Field(default=[], max_length=3)
    asns: list[int] = Field(default=[], max_length=50)
    prefixes: list[str] = Field(default=[], max_length=50)
    countries: list[str] = Field(default=[], max_length=50)
    min_severity: str = "low"

    @field_validator("kinds")
    @classmethod
    def _kinds(cls, value):
        for kind in value:
            if kind not in KINDS:
                raise ValueError(f"kinds must be among {', '.join(KINDS)}")
        return value

    @field_validator("asns")
    @classmethod
    def _asns(cls, value):
        if any(not 0 <= asn <= 4294967295 for asn in value):
            raise ValueError("an AS number is between 0 and 4294967295")
        return value

    @field_validator("prefixes")
    @classmethod
    def _prefixes(cls, value):
        try:
            return [str(ipaddress.ip_network(prefix, strict=False)) for prefix in value]
        except ValueError:
            raise ValueError("prefixes must look like 192.0.2.0/24 or 2001:db8::/32") from None

    @field_validator("countries")
    @classmethod
    def _countries(cls, value):
        if any(len(c) != 2 or not c.isalpha() for c in value):
            raise ValueError("countries are two-letter codes")
        return [c.upper() for c in value]

    @field_validator("min_severity")
    @classmethod
    def _severity(cls, value):
        if value not in SEVERITY:
            raise ValueError("min_severity must be low, medium or high")
        return value

    def matches(self, event: dict) -> bool:
        if self.kinds and event["kind"] not in self.kinds:
            return False

        if SEVERITY[event["severity"]] < SEVERITY[self.min_severity]:
            return False

        networks = [event["network"], event.get("new_origin") or {}]

        if self.asns and not any(n.get("asn") in self.asns for n in networks):
            return False

        if self.countries and not any(n.get("country") in self.countries for n in networks):
            return False

        if self.prefixes:
            wanted = [ipaddress.ip_network(p) for p in self.prefixes]
            touched = [ipaddress.ip_network(p) for p in event["prefixes"]]

            if not any(a.version == b.version and a.overlaps(b) for a in wanted for b in touched):
                return False

        return True


@dataclass(eq=False)
class Client:
    queue: asyncio.Queue
    filter: Filter
    pulse: bool = False
    key_id: str | None = None
    # Why the client must go: (websocket close code, reason).
    verdict: tuple[int, str] | None = None
    _gone: asyncio.Event = field(default_factory=asyncio.Event)

    def drop(self, code: int, reason: str) -> None:
        if self.verdict is None:
            self.verdict = (code, reason)
            self._gone.set()

            # Wake whoever is waiting for the next message.
            if self.queue.empty():
                self.queue.put_nowait((-1, ""))

    async def gone(self) -> None:
        await self._gone.wait()


def event_message(seq: int, change: str, event: dict) -> dict:
    return {"type": "event", "seq": seq, "change": change, "event": event}


class Hub:
    def __init__(self, connect, replay_limit: int):
        self.connect = connect
        self.replay_limit = replay_limit
        self.clients: set[Client] = set()
        self.latest_seq = 0
        self.last_pulse: dict | None = None
        self.last_pulse_at = 0.0
        self.healthy = False
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # -- lifecycle ---------------------------------------------------------

    def start(self, loop: asyncio.AbstractEventLoop) -> None:
        self._thread = threading.Thread(target=self._listen, args=(loop,), daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

        if self._thread:
            self._thread.join(timeout=3)

    def _listen(self, loop) -> None:
        """Runs in its own thread: psycopg's async mode does not work on the
        default Windows event loop, and this is one connection."""
        delay = 1.0

        while not self._stop.is_set():
            try:
                with self.connect() as conn:
                    conn.execute(f"LISTEN {EVENT_CHANNEL}")
                    conn.execute(f"LISTEN {PULSE_CHANNEL}")

                    if self.latest_seq == 0:
                        self.latest_seq = conn.execute("SELECT COALESCE(MAX(seq), 0) FROM event_log").fetchone()[0]
                    else:
                        self._catch_up(conn, loop)

                    self.healthy = True
                    delay = 1.0

                    while not self._stop.is_set():
                        # The generator holds the connection's lock, so it has
                        # to finish before the same connection can run a query.
                        for notice in list(conn.notifies(timeout=1.0, stop_after=1)):
                            if notice.channel == PULSE_CHANNEL:
                                loop.call_soon_threadsafe(self._pulse, json.loads(notice.payload))

                        # Asked every time, notified or not: the log is the
                        # truth and a notification only says when to look.
                        self._catch_up(conn, loop)

            except (psycopg.Error, OSError) as exc:
                self.healthy = False
                print(f"Feed listener lost Postgres ({type(exc).__name__}); retrying in {delay:g}s")
                self._stop.wait(delay)
                delay = min(delay * 2, 30)

    def _catch_up(self, conn, loop) -> None:
        rows = conn.execute(
            "SELECT seq, change, body FROM event_log WHERE seq > %s ORDER BY seq", (self.latest_seq,)
        ).fetchall()

        if rows:
            self.latest_seq = rows[-1][0]
            loop.call_soon_threadsafe(self._events, rows)

    # -- fan-out, on the event loop ----------------------------------------

    def _pulse(self, pulse: dict) -> None:
        self.last_pulse = pulse
        self.last_pulse_at = time.monotonic()
        text = json.dumps({"type": "pulse", **pulse})

        for client in self.clients:
            if client.pulse and not client.queue.full():
                client.queue.put_nowait((0, text))  # a missed pulse is no loss

    def _events(self, rows) -> None:
        for seq, change, event in rows:
            text = json.dumps(event_message(seq, change, event))

            for client in list(self.clients):
                if not client.filter.matches(event):
                    continue

                try:
                    client.queue.put_nowait((seq, text))
                except asyncio.QueueFull:
                    client.drop(1013, "Too slow. Reconnect with after=<last seq> to catch up.")

    def drop_key(self, key_id: str) -> None:
        for client in list(self.clients):
            if client.key_id == key_id:
                client.drop(4401, "This key was revoked.")
