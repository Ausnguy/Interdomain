"""The live feed: one Postgres listener, fanned out to every client."""

import asyncio
import ipaddress
import json
import threading
import time
from dataclasses import dataclass, field

import psycopg
from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, field_validator

from interdomain.storage.events import EVENT_CHANNEL, PULSE_CHANNEL, SEVERITY

KINDS = ("visibility_loss", "origin_change", "flapping")


def clean_prefix(text: str) -> str:
    try:
        # ip_network keeps a scope ("fe80::%eth0"), which no route has.
        if "%" in text:
            raise ValueError

        return str(ipaddress.ip_network(text.strip(), strict=False))
    except ValueError:
        raise ValueError("a prefix looks like 192.0.2.0/24 or 2001:db8::/32") from None


class Filter(BaseModel):
    """What a client wants. Empty lists mean everything; different fields
    must all match."""

    model_config = ConfigDict(extra="forbid")

    kinds: list[str] = Field(default=[], max_length=3)
    asns: list[int] = Field(default=[], max_length=50)
    prefixes: list[str] = Field(default=[], max_length=50)
    countries: list[str] = Field(default=[], max_length=50)
    min_severity: str = "low"
    _wanted: list = PrivateAttr(default_factory=list)
    _key: str = PrivateAttr(default="")

    def model_post_init(self, _context) -> None:
        self._wanted = [ipaddress.ip_network(prefix) for prefix in self.prefixes]
        self._key = self.model_dump_json()

    @property
    def key(self) -> str:
        """Equal for equal filters, so each is only worked out once."""
        return self._key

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
        return [clean_prefix(prefix) for prefix in value]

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

    def matches(self, event: dict, touched: list) -> bool:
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
            if not any(a.version == b.version and a.overlaps(b) for a in self._wanted for b in touched):
                return False

        return True


# The body lists 50 prefixes at most, and for a loss only those still gone. A
# filter has to look at every prefix the event ever touched.
LOG_ROWS = """
    SELECT log.seq, log.change, log.body, events.prefixes::text[]
    FROM event_log AS log JOIN events ON events.id = log.event_id
"""


def parse_networks(prefixes: list[str]) -> list:
    return [ipaddress.ip_network(prefix) for prefix in prefixes]


@dataclass(eq=False)
class Client:
    queue: asyncio.Queue
    filter: Filter
    pulse: bool = False
    key_id: str | None = None
    token: str = field(default="", repr=False)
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
    def __init__(self, connect):
        self.connect = connect
        self.clients: set[Client] = set()
        # The newest message handed to clients. Only the event loop moves it,
        # together with the hand-over, so it never promises what isn't queued.
        self.latest_seq = 0
        self._read = 0  # the newest row the listener thread has fetched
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

                    if self._read == 0:
                        self._read = conn.execute("SELECT COALESCE(MAX(seq), 0) FROM event_log").fetchone()[0]
                        self.latest_seq = self._read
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

            except Exception as exc:  # this thread must outlive anything
                self.healthy = False
                print(f"Feed listener stopped ({type(exc).__name__}); retrying in {delay:g}s")
                self._stop.wait(delay)
                delay = min(delay * 2, 30)

    def _catch_up(self, conn, loop) -> None:
        rows = conn.execute(
            LOG_ROWS + "WHERE log.seq > %s ORDER BY log.seq", (self._read,)
        ).fetchall()

        if rows:
            self._read = rows[-1][0]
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
        for seq, change, event, prefixes in rows:
            text = json.dumps(event_message(seq, change, event))
            touched = parse_networks(prefixes)
            verdicts: dict[str, bool] = {}
            self.latest_seq = seq

            for client in list(self.clients):
                key = client.filter.key

                if key not in verdicts:
                    verdicts[key] = client.filter.matches(event, touched)

                if not verdicts[key]:
                    continue

                try:
                    client.queue.put_nowait((seq, text))
                except asyncio.QueueFull:
                    client.drop(1013, "Too slow. Reconnect with after=<last seq> to catch up.")

    def drop_key(self, key_id: str) -> None:
        for client in list(self.clients):
            if client.key_id == key_id:
                client.drop(4401, "This key was revoked.")
