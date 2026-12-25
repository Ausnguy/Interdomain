"""Turns the raw RIS Live stream into a small number of events.

Three kinds of event, all of which need several independent observers to
agree before anything is published:

- visibility_loss: prefixes of one network withdrawn by most of the RIS peers
  that normally carry them.
- origin_change: a prefix announced by an AS that does not normally originate
  it, checked against RPKI.
- flapping: prefixes repeatedly withdrawn and re-announced.

Pure and in-memory: time comes from the messages, storage happens elsewhere.
process() is the hot path and only updates counters; tick() does the judging.
"""

import ipaddress
import secrets
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Iterable

from interdomain.processing.origins import flatten_path, origin_asn
from interdomain.processing.reference import Reference


@dataclass(frozen=True)
class Settings:
    # A freshly started detector only learns for this long: RIPE's baseline is
    # up to eight hours old, so everything that moved since looks new at first.
    warmup: float = 900
    # The feed never pauses this long by itself; if it does, we were cut off.
    feed_gap: float = 20

    # visibility_loss. A prefix counts as gone when this share of its usual
    # peers has withdrawn it, and stays gone that long (BGP path hunting makes
    # many short-lived withdrawals).
    loss_share: float = 0.6
    loss_hold: float = 120
    restored_share: float = 0.3
    min_usual_peers: int = 50
    # Nothing changed for this long: stop calling it ongoing.
    loss_give_up: float = 6 * 3600

    # origin_change.
    origin_min_peers: int = 10
    origin_min_peer_asns: int = 5
    origin_min_collectors: int = 3
    origin_window: float = 900
    origin_quiet: float = 1800

    # flapping, per bucket.
    flap_bucket: float = 600
    flap_min_peers: int = 20
    flap_min_withdrawals: int = 4
    flap_quiet: float = 1200

    max_prefixes_listed: int = 50
    max_timeline: int = 40


# Networks that announce and withdraw on purpose, for measurement.
# https://ris.ripe.net/docs/routing-beacons/
BEACON_ORIGINS = frozenset({12654})
BEACON_SPACE = tuple(
    ipaddress.ip_network(p) for p in ("84.205.64.0/19", "93.175.144.0/20", "2001:7fb::/32")
)


def is_measurement(prefix: str) -> bool:
    network = ipaddress.ip_network(prefix)
    return any(network.version == space.version and network.subnet_of(space) for space in BEACON_SPACE)


def is_public_asn(asn: int) -> bool:
    return not (
        asn in (0, 23456, 65535, 4294967295)
        or 64496 <= asn <= 65534
        or 65536 <= asn <= 65551
        or 4200000000 <= asn <= 4294967294
    )


@dataclass
class Event:
    id: str
    kind: str
    asn: int
    started: float
    updated: float
    severity: str = "low"
    ended: float | None = None
    outcome: str | None = None
    peers: int = 0
    peers_usual: int = 0
    collectors: set[str] = field(default_factory=set)
    # Every prefix touched, and for losses the ones still gone.
    prefixes: dict[str, float] = field(default_factory=dict)
    open_prefixes: set[str] = field(default_factory=set)
    prefixes_usual: int = 0
    peak: int = 0
    other_asn: int | None = None
    rpki: str | None = None
    path: list[int] = field(default_factory=list)

    timeline: list[dict] = field(default_factory=list)
    last_change: float = 0.0
    spread: dict | None = None


def _iso(value: float | None) -> str | None:
    if value is None:
        return None

    return datetime.fromtimestamp(value, timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def new_event_id() -> str:
    return "ev_" + secrets.token_hex(6)


@dataclass
class _Candidate:
    first: float
    last: float
    # vantage point -> when it first announced this origin
    peers: dict[str, float]
    collectors: set[str]
    path: list[int]
    peer_asns: set[str]


def spread_of(prefix: str, seen: dict[str, float]) -> dict:
    """The order in which vantage points saw it: seconds after the first one,
    grouped by collector."""
    first = min(seen.values())
    collectors: dict[str, list[float]] = defaultdict(list)

    for peer, at in seen.items():
        collectors[peer.partition(".")[0].partition(" ")[0]].append(round(at - first, 1))

    return {
        "prefix": prefix,
        "started_at": _iso(first),
        "collectors": {name: sorted(times) for name, times in sorted(collectors.items())},
    }


class Detector:
    def __init__(self, reference: Reference, settings: Settings = Settings()):
        self.settings = settings
        self.started: float | None = None
        self.now = 0.0

        # prefix -> {peer address: time it withdrew}. Only withdrawn state is
        # kept, so memory follows what is broken, not the whole table.
        self.withdrawn: dict[str, dict[str, float]] = {}
        self.lost_since: dict[str, float] = {}
        self.dirty: set[str] = set()

        self.candidates: dict[tuple[str, int], _Candidate] = {}
        self.accepted: dict[str, set[int]] = defaultdict(set)

        self.flaps: dict[str, dict[str, int]] = {}
        self.flap_started = 0.0

        self.open: dict[tuple, Event] = {}
        self.changed: dict[str, tuple[Event, str]] = {}
        self.pending: list[tuple[tuple, Event, str]] = []
        self.tick_peers: set[str] = set()
        self.set_reference(reference)

    # -- reference ---------------------------------------------------------

    def set_reference(self, reference: Reference) -> None:
        # A prefix that is gone right now is missing from a fresh dump. Keep
        # what we knew, or its event could never be resolved.
        previous = getattr(self, "routes", {})

        for prefix in self.lost_since:
            if prefix in previous:
                reference.routes.setdefault(prefix, previous[prefix])

        self.reference = reference
        self.routes = reference.routes
        self.usual_count: Counter[int] = Counter()

        for origins in reference.routes.values():
            for asn, peers in origins.items():
                if peers >= self.settings.min_usual_peers:
                    self.usual_count[asn] += 1

    def _usual(self, prefix: str) -> tuple[int, int] | None:
        """(main origin, number of peers that normally carry the prefix)."""
        origins = self.routes.get(prefix)

        if not origins:
            return None

        return max(origins, key=origins.__getitem__), sum(origins.values())

    # -- hot path ----------------------------------------------------------

    def process(self, message: dict[str, Any]) -> None:
        now = float(message.get("timestamp") or 0)

        if now > self.now:
            if self.now and now - self.now > self.settings.feed_gap:
                self._feed_gap(now)

            self.now = now

            if self.started is None:
                self.started = now
                self.flap_started = now

        # One router can feed several collectors; each is its own vantage point.
        peer = f"{message.get('host')} {message.get('peer')}"

        if message.get("type") in ("STATE", "RIS_PEER_STATE"):
            # The session itself went away: its silence says nothing about
            # any particular prefix any more.
            if message.get("state") == "down":
                self._forget_peer(peer)
            return

        self.tick_peers.add(peer)
        withdrawn = self.withdrawn
        routes = self.routes

        for prefix in message.get("withdrawals") or ():
            if prefix not in routes:
                continue

            peers = withdrawn.get(prefix)

            if peers is None:
                withdrawn[prefix] = {peer: now}
            elif peer not in peers:
                peers[peer] = now
            else:
                continue

            self.dirty.add(prefix)
            counts = self.flaps.get(prefix)

            if counts is None:
                self.flaps[prefix] = {peer: 1}
            else:
                counts[peer] = counts.get(peer, 0) + 1

        announcements = message.get("announcements")

        if not announcements:
            return

        origin = origin_asn(message.get("path"))

        for announcement in announcements:
            for prefix in announcement.get("prefixes") or ():
                peers = withdrawn.get(prefix)

                if peers is not None and peers.pop(peer, None) is not None:
                    self.dirty.add(prefix)

                if origin is None:
                    continue

                usual = routes.get(prefix)

                if usual is not None and origin in usual:
                    continue

                accepted = self.accepted.get(prefix)

                if accepted is not None and origin in accepted:
                    continue

                self._candidate(prefix, origin, peer, message, now)

    def _candidate(self, prefix: str, origin: int, peer: str, message: dict, now: float) -> None:
        candidate = self.candidates.get((prefix, origin))

        if candidate is None:
            self.candidates[(prefix, origin)] = _Candidate(
                now, now, {peer: now}, {message.get("host") or ""}, flatten_path(message.get("path")) or [],
                {message.get("peer_asn") or ""},
            )
            return

        candidate.last = now
        candidate.peers.setdefault(peer, now)
        candidate.collectors.add(message.get("host") or "")
        candidate.peer_asns.add(message.get("peer_asn") or "")

    def _feed_gap(self, now: float) -> None:
        """We were blind for a while, so what we think is withdrawn may have
        come back unseen. Start over rather than report ghosts."""
        gap = now - self.now
        self.withdrawn.clear()
        self.lost_since.clear()
        self.dirty.clear()
        self.candidates.clear()
        self.flaps.clear()
        self.flap_started = now

        for key, event in list(self.open.items()):
            if key[0] == "visibility_loss":
                self.pending.append((key, event, f"Our feed dropped for {gap:.0f}s, so we lost track of this one."))

    def _forget_peer(self, peer: str) -> None:
        for prefix, peers in self.withdrawn.items():
            if peers.pop(peer, None) is not None:
                self.dirty.add(prefix)

    # -- judging -----------------------------------------------------------

    @property
    def warming_up(self) -> bool:
        return self.started is None or self.now - self.started < self.settings.warmup

    def tick(self) -> list[tuple[Event, str]]:
        """Judge what changed since the last call. Returns (event, change)
        pairs, where change is opened, updated or closed."""
        self.changed = {}

        for key, event, note in self.pending:
            self._close(key, event, "interrupted", note)

        self.pending = []
        self._judge_losses()
        self._judge_origins()
        self._judge_flaps()
        return list(self.changed.values())

    def _mark(self, event: Event, change: str, note: str | None = None) -> None:
        event.updated = self.now
        previous = self.changed.get(event.id)

        if previous and previous[1] == "opened" and change == "updated":
            change = "opened"

        if note:
            if len(event.timeline) >= self.settings.max_timeline:
                # Keep how it started; drop from the middle.
                del event.timeline[self.settings.max_timeline // 2]

            event.timeline.append({"at": _iso(self.now), "text": note})

        self.changed[event.id] = (event, change)

    def _judge_losses(self) -> None:
        settings = self.settings
        now = self.now
        touched: dict[int, list[tuple[str, bool, int, int]]] = defaultdict(list)

        for prefix in list(self.dirty):
            peers = self.withdrawn.get(prefix)
            usual = self._usual(prefix)

            if not peers:
                self.withdrawn.pop(prefix, None)

            if usual is None or usual[1] < settings.min_usual_peers or usual[0] in BEACON_ORIGINS:
                self.dirty.discard(prefix)
                continue

            asn, usual_peers = usual
            gone = len(peers or ())
            share = gone / usual_peers
            event = self.open.get(("visibility_loss", asn))
            is_open = event is not None and prefix in event.open_prefixes

            if share >= settings.loss_share:
                since = self.lost_since.setdefault(prefix, now)

                if is_open:
                    self.dirty.discard(prefix)
                    event.peers = max(event.peers, gone)
                elif now - since >= settings.loss_hold:
                    self.dirty.discard(prefix)
                    touched[asn].append((prefix, True, gone, usual_peers))
                # Otherwise stay dirty: the hold timer must be checked again.
            else:
                self.dirty.discard(prefix)

                if share <= settings.restored_share:
                    self.lost_since.pop(prefix, None)

                    if is_open:
                        touched[asn].append((prefix, False, gone, usual_peers))
                elif not is_open:
                    self.lost_since.pop(prefix, None)

        for asn, changes in touched.items():
            self._apply_losses(asn, changes)

        for key, event in list(self.open.items()):
            if key[0] == "visibility_loss" and now - event.last_change >= settings.loss_give_up:
                self._close(key, event, "not_restored", "No change for six hours. This may be deliberate.")

    def _apply_losses(self, asn: int, changes: list[tuple[str, bool, int, int]]) -> None:
        key = ("visibility_loss", asn)
        event = self.open.get(key)
        lost = [c for c in changes if c[1]]
        back = [c for c in changes if not c[1]]

        if event is None:
            if not lost:
                return

            if self.warming_up:
                return

            event = Event(
                id=new_event_id(),
                kind="visibility_loss",
                asn=asn,
                started=min(self.lost_since[c[0]] for c in lost),
                updated=self.now,
                prefixes_usual=max(self.usual_count.get(asn, 0), len(lost)),
            )
            event.timeline.append({"at": _iso(event.started), "text": "First withdrawals."})
            widest = max(lost, key=lambda c: c[2])[0]
            event.spread = spread_of(widest, self.withdrawn[widest])
            self.open[key] = event
            change = "opened"
        else:
            change = "updated"

        for prefix, _, gone, usual_peers in lost:
            event.open_prefixes.add(prefix)
            event.prefixes.setdefault(prefix, self.now)

            if gone > event.peers:
                event.peers, event.peers_usual = gone, usual_peers

        for prefix, *_ in back:
            event.open_prefixes.discard(prefix)

        event.last_change = self.now
        event.peak = max(event.peak, len(event.open_prefixes))
        event.severity = self._loss_severity(event)
        notes = []

        if lost:
            notes.append(f"{len(lost)} prefix{'es' * (len(lost) > 1)} lost")

        if back:
            notes.append(f"{len(back)} back")

        note = ", ".join(notes) + f". {len(event.open_prefixes)} still gone."

        if not event.open_prefixes:
            self._close(key, event, "restored", f"All {len(event.prefixes)} back." if len(event.prefixes) > 1 else "Back.")
        else:
            self._mark(event, change, note)

    @staticmethod
    def _loss_severity(event: Event) -> str:
        share = event.peak / max(event.prefixes_usual, 1)

        if event.peak >= 10 and share >= 0.5 or event.peak >= 200:
            return "high"

        if event.peak >= 20 or (event.peak >= 3 and share >= 0.5):
            return "medium"

        return "low"

    def _close(self, key: tuple, event: Event, outcome: str, note: str) -> None:
        event.ended = self.now
        event.outcome = outcome
        self.open.pop(key, None)
        self._mark(event, "closed", note)

    # -- origins -----------------------------------------------------------

    def _judge_origins(self) -> None:
        settings = self.settings
        now = self.now
        ready = []

        for key, candidate in list(self.candidates.items()):
            if (
                len(candidate.peers) >= settings.origin_min_peers
                and len(candidate.peer_asns) >= settings.origin_min_peer_asns
                and len(candidate.collectors) >= settings.origin_min_collectors
            ):
                ready.append((key, candidate))
                del self.candidates[key]
            elif now - candidate.last > settings.origin_window:
                del self.candidates[key]

        for (prefix, origin), candidate in ready:
            self.accepted[prefix].add(origin)

            if not self.warming_up:
                self._new_origin(prefix, origin, candidate)

        for key, event in list(self.open.items()):
            if key[0] == "origin_change" and now - event.last_change >= settings.origin_quiet:
                self._close(key, event, "settled", "No new prefixes for 30 minutes.")

    def _new_origin(self, prefix: str, origin: int, candidate: _Candidate) -> None:
        usual = self._usual(prefix)
        state, authorised = self.reference.rpki.validate(prefix, origin)

        if usual is not None:
            if usual[1] < self.settings.min_usual_peers:
                return  # hardly anyone carried it before, so nothing was normal

            expected = usual[0]
        elif state == "invalid_origin" and authorised:
            # Not a prefix anyone normally announces, but the address space
            # belongs to somebody else: a more specific route.
            expected = authorised[0]
        else:
            return  # new address space being used for the first time

        if not is_public_asn(origin) or expected in BEACON_ORIGINS or is_measurement(prefix):
            return

        key = ("origin_change", origin, expected)
        event = self.open.get(key)
        change = "updated"

        if event is None:
            event = Event(
                id=new_event_id(),
                kind="origin_change",
                asn=expected,
                other_asn=origin,
                started=candidate.first,
                updated=self.now,
                rpki=state,
                path=candidate.path,
                prefixes_usual=self.usual_count.get(expected, 0),
            )
            event.timeline.append({"at": _iso(candidate.first), "text": "First announcement."})
            event.spread = spread_of(prefix, candidate.peers)
            self.open[key] = event
            change = "opened"

        event.prefixes.setdefault(prefix, self.now)
        event.peak = len(event.prefixes)
        event.collectors |= candidate.collectors

        if len(candidate.peers) > event.peers:
            event.peers = len(candidate.peers)
            event.peers_usual = usual[1] if usual else 0

        # The worst state seen speaks for the event.
        order = ("valid", "not_found", "invalid_length", "invalid_origin")
        event.rpki = max(event.rpki or "valid", state, key=order.index)
        event.last_change = self.now
        event.severity = self._origin_severity(event)
        self._mark(event, change, f"AS{origin} announced {prefix}, seen by {len(candidate.peers)} peers.")

    def _origin_severity(self, event: Event) -> str:
        if event.rpki == "valid" or self.same_operator(event.asn, event.other_asn):
            return "low"

        if event.rpki == "invalid_origin":
            return "high" if event.peers >= 50 else "medium"

        return "medium" if event.peers >= 100 else "low"

    def same_operator(self, a: int | None, b: int | None) -> bool:
        """Do the registered names suggest one company? A hint, not proof."""
        first, second = (self.reference.networks.get(asn or 0) for asn in (a, b))

        if first is None or second is None:
            return False

        def words(network) -> list[str]:
            return [w for w in "".join(c if c.isalnum() else " " for c in network.name.lower()).split() if len(w) > 2]

        left, right = words(first), words(second)
        return bool(left and right and left[0] == right[0])

    # -- flapping ----------------------------------------------------------

    def _judge_flaps(self) -> None:
        settings = self.settings
        now = self.now

        if now - self.flap_started >= settings.flap_bucket:
            flaps, self.flaps = self.flaps, {}
            self.flap_started = now
            by_origin: dict[int, list[tuple[str, int, int]]] = defaultdict(list)

            for prefix, counts in flaps.items():
                noisy = [n for n in counts.values() if n >= settings.flap_min_withdrawals]

                if len(noisy) < settings.flap_min_peers:
                    continue

                usual = self._usual(prefix)

                if usual is None or usual[0] in BEACON_ORIGINS or usual[1] < settings.min_usual_peers:
                    continue

                by_origin[usual[0]].append((prefix, len(noisy), max(noisy)))

            if not self.warming_up:
                for asn, prefixes in by_origin.items():
                    self._flapping(asn, prefixes)

        for key, event in list(self.open.items()):
            if key[0] == "flapping" and now - event.last_change >= settings.flap_quiet:
                self._close(key, event, "settled", "Quiet for 20 minutes.")

    def _flapping(self, asn: int, prefixes: list[tuple[str, int, int]]) -> None:
        key = ("flapping", asn)
        event = self.open.get(key)
        change = "updated"

        if event is None:
            event = Event(
                id=new_event_id(),
                kind="flapping",
                asn=asn,
                started=self.now - self.settings.flap_bucket,
                updated=self.now,
                prefixes_usual=self.usual_count.get(asn, 0),
            )
            self.open[key] = event
            change = "opened"

        for prefix, _, _ in prefixes:
            event.prefixes.setdefault(prefix, self.now)

        event.peers = max([event.peers, *(peers for _, peers, _ in prefixes)])
        event.peak = max(event.peak, len(prefixes))
        event.last_change = self.now
        event.severity = "medium" if event.peak >= 20 else "low"
        most = max(times for _, _, times in prefixes)
        self._mark(
            event,
            change,
            f"{len(prefixes)} prefix{'es' * (len(prefixes) > 1)} withdrawn up to {most} times in 10 minutes.",
        )

    # -- output ------------------------------------------------------------

    def network(self, asn: int | None) -> dict | None:
        if asn is None:
            return None

        found = self.reference.networks.get(asn)
        return {
            "asn": asn,
            "name": found.name if found else f"AS{asn}",
            "country": found.country if found else None,
        }

    def describe(self, event: Event) -> dict:
        """The public JSON shape. The API returns it unchanged."""
        listed = sorted(event.open_prefixes or event.prefixes)
        body = {
            "id": event.id,
            "kind": event.kind,
            "severity": event.severity,
            "status": "closed" if event.ended else "open",
            "outcome": event.outcome,
            "started_at": _iso(event.started),
            "updated_at": _iso(event.updated),
            "ended_at": _iso(event.ended),
            "duration_seconds": int((event.ended or self.now) - event.started),
            "network": self.network(event.asn),
            "prefixes": listed[: self.settings.max_prefixes_listed],
            "prefix_count": len(event.prefixes),
            "prefixes_usual": event.prefixes_usual,
            "peers": event.peers,
            "timeline": event.timeline,
        }

        if event.kind == "visibility_loss":
            body["prefixes_gone"] = len(event.open_prefixes)
            body["prefixes_gone_peak"] = event.peak
            # The baseline is hours old, so slightly more peers can turn up.
            body["peers_usual"] = max(event.peers_usual, event.peers)

        if event.kind == "origin_change":
            body["new_origin"] = self.network(event.other_asn)
            body["rpki"] = event.rpki
            body["same_operator_hint"] = self.same_operator(event.asn, event.other_asn)
            body["as_path"] = [self.network(asn) for asn in collapse(event.path)]

        body["summary"] = summarise(body)
        return body


def collapse(path: list[int]) -> list[int]:
    """The path without prepending: repeated hops counted once."""
    return [asn for index, asn in enumerate(path) if index == 0 or asn != path[index - 1]]


def _count(number: int, noun: str) -> str:
    plural = {"prefix": "prefixes"}.get(noun, noun + "s")
    return f"{number:,} {noun if number == 1 else plural}"


def summarise(event: dict) -> str:
    """One plain sentence. Says what was seen, never why."""
    name = event["network"]["name"]
    other = (event.get("new_origin") or {}).get("name")

    if name == other:
        # One company, two AS numbers. Without them this reads as nonsense.
        name = f"{name} (AS{event['network']['asn']})"
        other = f"{other} (AS{event['new_origin']['asn']})"

    if event["kind"] == "visibility_loss":
        peak, usual = event["prefixes_gone_peak"], event["prefixes_usual"]
        what = f"all {_count(usual, 'prefix')}" if peak >= usual > 1 else (
            "its only prefix" if usual <= 1 else f"{peak:,} of {_count(usual, 'prefix')}"
        )

        if event["outcome"] == "restored":
            return f"{name} lost {what}, and got them back." if peak > 1 else f"{name} lost {what}, and got it back."

        return f"{name} lost {what}."

    if event["kind"] == "origin_change":
        verdict = {
            "invalid_origin": "RPKI says it shouldn't.",
            "invalid_length": "RPKI says the prefix is too specific.",
            "valid": "RPKI says that's fine.",
            "not_found": "RPKI has no opinion.",
        }[event["rpki"]]
        return f"{other} is announcing {_count(event['prefix_count'], 'prefix')} that normally belong{'s' * (event['prefix_count'] == 1)} to {name.rstrip('.')}. {verdict}"

    return f"{name} has {_count(event['prefix_count'], 'prefix')} that won't sit still."


def run(detector: Detector, messages: Iterable[dict], interval: float = 5.0):
    """Drive a detector from message time. Used by the replay tool and tests."""
    next_tick = None

    for message in messages:
        detector.process(message)

        if next_tick is None:
            next_tick = detector.now + interval
        elif detector.now >= next_tick:
            next_tick = detector.now + interval
            yield from detector.tick()
