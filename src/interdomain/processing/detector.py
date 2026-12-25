"""Turns the raw RIS Live stream into a small number of events.

Three kinds of event, all of which need several independent observers to
agree before anything is published:

- visibility_loss: prefixes of one network withdrawn by most of the 
  peers that normally carry them.
- origin_change: a prefix announced by an AS that does not normally originate
  it, or a piece of somebody else's prefix, checked against RPKI.
- flapping: prefixes repeatedly withdrawn and announced again.

Pure and in-memory: time comes from the messages, storage happens elsewhere.
process() is the hot path and only updates counters; tick() does the judging.
"""

import ipaddress
import secrets
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from interdomain.processing.origins import flatten_path, origin_asn
from interdomain.processing.reference import Reference, Rpki


@dataclass(frozen=True)
class Settings:
    # A freshly started detector only listens for this long. What is still
    # broken when it ends is reported then.
    warmup: float = 900
    # The feed never pauses this long by itself; if it does, we were cut off.
    feed_gap: float = 20
    # A message from further ahead than this has a broken clock. Has to stay
    # below feed_gap, or one fast clock would look like a hole in the feed.
    max_future: float = 15

    # visibility_loss. A prefix counts as gone when this share of its usual
    # peers has withdrawn it, and stays gone that long (path hunting
    # makes many short-lived withdrawals).
    loss_share: float = 0.6
    loss_hold: float = 120
    restored_share: float = 0.3
    min_usual_peers: int = 50
    # Prefixes a network loses within this long of each other are one event.
    loss_together: float = 300

    # origin_change, counted over peers that say so right now.
    origin_min_peers: int = 10
    origin_min_peer_asns: int = 5
    origin_min_collectors: int = 3
    origin_gone_peers: int = 3
    # An origin this few peers normally see is not "usual".
    usual_origin_peers: int = 10
    usual_origin_share: float = 0.05

    # flapping, per bucket.
    flap_bucket: float = 600
    flap_min_peers: int = 20
    flap_min_share: float = 0.25
    flap_min_peer_asns: int = 10
    flap_min_withdrawals: int = 4
    flap_quiet: float = 1200

    # The same thing happening again within this long continues its event.
    reopen_within: float = 900
    # Nothing changed for this long: stop calling it ongoing.
    give_up: float = 6 * 3600

    max_prefixes_listed: int = 50
    max_timeline: int = 40


# Networks that announce and withdraw on purpose, for measurement.
# https://ris.ripe.net/docs/routing-beacons/
BEACON_ORIGINS = frozenset({12654})
BEACON_SPACE = tuple(
    ipaddress.ip_network(p) for p in ("84.205.64.0/19", "93.175.144.0/20", "2001:7fb::/32")
)

# Words that say nothing about who a company is.
GENERIC_WORDS = frozenset(
    "inc incorporated llc llp ltd limited co company corp corporation gmbh ag sa sas sarl srl spa bv nv ab as oy "
    "plc pte pty pvt private jsc pjsc ojsc ooo zao the of and de la group holding holdings network networks "
    "telecom telecommunications communications internet services service".split()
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
    # The most peers that agreed, and how many normally carry it.
    peers: int = 0
    peers_usual: int = 0
    # Every prefix touched -> (peers now, usual, covering prefix).
    prefixes: dict[str, tuple[int, int, str | None]] = field(default_factory=dict)
    open_prefixes: set[str] = field(default_factory=set)
    # How many the network normally announces.
    prefixes_usual: int = 0
    peak: int = 0
    # Losses only: gone with no broader route left, and how much space that is.
    dark_peak: int = 0
    dark_addresses: int = 0
    other_asn: int | None = None
    rpki: dict[str, str] = field(default_factory=dict)
    path: list[int] = field(default_factory=list)
    timeline: list[dict] = field(default_factory=list)
    last_change: float = 0.0
    last_loss: float = 0.0
    spread: dict | None = None


def _iso(value: float | None) -> str | None:
    if value is None:
        return None

    return datetime.fromtimestamp(value, timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def new_event_id() -> str:
    return "ev_" + secrets.token_hex(6)


@dataclass(slots=True)
class _Loss:
    """A prefix past the threshold. Remembers what was normal when it went,
    because a fresh baseline would no longer know."""

    since: float
    asn: int
    usual: int
    # Peers whose own session died since. They can't vote either way.
    absent: set[str] = field(default_factory=set)
    # Its event closed without a recovery, so don't open another one.
    told: bool = False


def spread_of(prefix: str, seen: dict[str, float]) -> dict:
    """The order in which peers saw it: seconds after the first one,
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
    def __init__(
        self,
        reference: Reference,
        settings: Settings = Settings(),
        wall_clock: Callable[[], float] | None = None,
    ):
        self.settings = settings
        self.wall_clock = wall_clock
        self.started: float | None = None
        self.now = 0.0
        self.peer_asn: dict[str, str] = {}
        self.tick_peers: set[str] = set()

        # prefix -> {peer: when it withdrew}. Only withdrawn state is
        # kept, so memory follows what is broken, not the whole table.
        self.withdrawn: dict[str, dict[str, float]] = {}
        self.dirty: set[str] = set()
        self.losses: dict[str, _Loss] = {}
        self.loss_event: dict[str, Event] = {}

        # prefix -> {peer: (unusual origin it says, since when)}.
        self.foreign: dict[str, dict[str, tuple[int, float]]] = {}
        self.foreign_dirty: set[str] = set()
        self.sample_path: dict[str, dict[int, list[int]]] = {}
        # Who a prefix outside the baseline belongs to, worked out once.
        self.owner_cache: dict[str, int | None] = {}
        # Changes that lasted long enough to be the new normal.
        self.adopted: dict[tuple[str, int], float] = {}

        self.flaps: dict[str, dict[str, int]] = {}
        self.flap_started = 0.0

        self.open: dict[str, Event] = {}
        self.by_key: dict[tuple, Event] = {}
        self.closed_recently: dict[tuple, Event] = {}
        self.changed: dict[str, tuple[Event, str]] = {}
        # Events to close at the next tick: (event, outcome, note).
        self.pending: list[tuple[Event, str, str]] = []
        # Set when an event says "invalid": time to look at RPKI again.
        self.wants_rpki = False
        self.rpki_changed = False
        self.set_reference(reference)

    # -- reference ---------------------------------------------------------

    def set_reference(self, reference: Reference) -> None:
        if not reference.rpki.roas and hasattr(self, "reference"):
            reference.rpki = self.reference.rpki  # renewed separately

        self.reference = reference
        self.routes = reference.routes
        self.owner_cache.clear()
        self.usual_count: Counter[int] = Counter()

        for origins in reference.routes.values():
            for asn, peers in origins.items():
                if peers >= self.settings.min_usual_peers:
                    self.usual_count[asn] += 1

        self._settle_with_reference()

    def set_rpki(self, rpki: Rpki) -> None:
        self.reference.rpki = rpki
        self.owner_cache.clear()
        self.wants_rpki = False
        self.rpki_changed = True

    def _settle_with_reference(self) -> None:
        """A newer baseline already includes what happened before it was made.
        Counting that again would turn old news into new outages."""
        made = self.reference.built_at

        for prefix in list(self.withdrawn):
            if prefix in self.loss_event:
                continue  # an open event keeps the baseline it started with

            peers = {peer: at for peer, at in self.withdrawn[prefix].items() if at >= made}
            self.losses.pop(prefix, None)

            if peers:
                self.withdrawn[prefix] = peers
                self.dirty.add(prefix)
            else:
                del self.withdrawn[prefix]
                self.dirty.discard(prefix)

        for prefix in list(self.losses):
            if prefix not in self.withdrawn and prefix not in self.loss_event:
                del self.losses[prefix]

        def is_normal_now(prefix: str, origin: int) -> bool:
            origins = self.routes.get(prefix)
            return origins is not None and self._is_usual_origin(origins, origin)

        for event in self.open.values():
            if event.kind == "origin_change" and event.open_prefixes:
                event.open_prefixes = {p for p in event.open_prefixes if not is_normal_now(p, event.other_asn)}

                if not event.open_prefixes:
                    self.pending.append((event, "settled", "RIPE's latest snapshot lists this as the normal state."))

        for prefix, claims in list(self.foreign.items()):
            kept = {peer: said for peer, said in claims.items() if not is_normal_now(prefix, said[0])}

            if kept:
                self.foreign[prefix] = kept
            else:
                del self.foreign[prefix]
                self.sample_path.pop(prefix, None)

        week = 7 * 86400
        self.adopted = {
            key: at for key, at in self.adopted.items() if not is_normal_now(*key) and self.now - at < week
        }

    def _usual(self, prefix: str) -> tuple[int, int] | None:
        """(main origin, number of peers that normally carry it)."""
        origins = self.routes.get(prefix)

        if not origins:
            return None

        return max(origins, key=origins.__getitem__), sum(origins.values())

    def _is_usual_origin(self, origins: dict[int, int], origin: int) -> bool:
        seen = origins.get(origin)

        if not seen:
            return False

        # A handful of stray peers must not make an origin look established.
        return seen >= self.settings.usual_origin_peers or seen >= self.settings.usual_origin_share * sum(origins.values())

    def covering(self, prefix: str, even_if_lost: bool = False) -> tuple[str, int] | None:
        """The closest broader route that is normally well carried and isn't
        gone itself, with its origin. Default routes don't count."""
        network = ipaddress.ip_network(prefix)

        for length in range(network.prefixlen - 1, 7 if network.version == 4 else 15, -1):
            wider = str(network.supernet(new_prefix=length))
            usual = self._usual(wider)

            if usual and usual[1] >= self.settings.min_usual_peers and (even_if_lost or wider not in self.losses):
                return wider, usual[0]

        return None

    def _owner(self, prefix: str) -> int | None:
        """Whose address space is this? None when nobody's in particular."""
        usual = self._usual(prefix)

        if usual is not None and usual[1] >= self.settings.min_usual_peers:
            return usual[0]

        if prefix not in self.owner_cache:
            # Space keeps its owner while the owner's route is down.
            covering = self.covering(prefix, even_if_lost=True)
            # Failing a broader route, ask who RPKI says may use the space.
            authorised = [asn for asn, _ in self.reference.rpki.covering(prefix) if asn]
            self.owner_cache[prefix] = covering[1] if covering else authorised[0] if authorised else None

        return self.owner_cache[prefix]

    # -- hot path ----------------------------------------------------------

    def process(self, message: dict[str, Any]) -> None:
        if message.get("type") == "INTERDOMAIN_GAP":
            # From our own producer: it was not listening to these for a while.
            # Its clock is ours, not the feed's, so it must not move time.
            hosts = set(message.get("hosts") or ())
            self._forget_peers({p for p in self.peer_asn if p.partition(" ")[0] in hosts})
            return

        now = float(message.get("timestamp") or 0)

        if self.wall_clock is not None and now > self.wall_clock() + self.settings.max_future:
            now = self.now

        if now > self.now:
            if self.now and now - self.now > self.settings.feed_gap:
                self._feed_gap(now)

            self.now = now

            if self.started is None:
                self.started = now
                self.flap_started = now

        # One router can feed several collectors; each is its own peer.
        peer = f"{message.get('host')} {message.get('peer')}"

        if message.get("type") in ("STATE", "RIS_PEER_STATE"):
            # The session itself went away: its silence says nothing about
            # any particular prefix any more.
            if message.get("state") == "down" and self.peer_asn.pop(peer, None) is not None:
                self._forget_peers({peer})
            return

        self.tick_peers.add(peer)
        self.peer_asn[peer] = message.get("peer_asn") or ""
        withdrawn = self.withdrawn
        foreign = self.foreign
        routes = self.routes

        for prefix in message.get("withdrawals") or ():
            claims = foreign.get(prefix)

            if claims is not None and claims.pop(peer, None) is not None:
                self.foreign_dirty.add(prefix)

            if prefix not in routes and prefix not in self.losses:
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

                loss = self.losses.get(prefix)

                if loss is not None and peer in loss.absent:
                    loss.absent.discard(peer)
                    self.dirty.add(prefix)

                claims = foreign.get(prefix)
                origins = routes.get(prefix)

                if origin is None or (origins is not None and self._is_usual_origin(origins, origin)):
                    if claims is not None and claims.pop(peer, None) is not None:
                        self.foreign_dirty.add(prefix)
                    continue

                if claims is not None:
                    said = claims.get(peer)

                    if said is not None and said[0] == origin:
                        continue

                if (prefix, origin) in self.adopted or self._owner(prefix) in (None, origin):
                    if claims is not None and claims.pop(peer, None) is not None:
                        self.foreign_dirty.add(prefix)
                    continue

                if claims is None:
                    claims = foreign[prefix] = {}

                claims[peer] = (origin, now)
                self.foreign_dirty.add(prefix)

                paths = self.sample_path.setdefault(prefix, {})

                if origin not in paths:
                    paths[origin] = flatten_path(message.get("path")) or []

    def _feed_gap(self, now: float) -> None:
        """We were blind for a while, so what we think is withdrawn may have
        come back unseen. Start over rather than report ghosts."""
        gap = now - self.now

        for state in (
            self.withdrawn, self.dirty, self.losses, self.loss_event,
            self.foreign, self.foreign_dirty, self.sample_path, self.flaps, self.closed_recently,
        ):
            state.clear()

        self.flap_started = now

        for event in self.open.values():
            if event.kind != "flapping":
                self.pending.append((event, "interrupted", f"Feed interrupted for {gap:.0f} s, so this event can't be followed any further."))

    def _forget_peers(self, gone: set[str]) -> None:
        for prefix, peers in self.withdrawn.items():
            for peer in gone & peers.keys():
                del peers[peer]
                self.dirty.add(prefix)

                if prefix in self.losses:
                    self.losses[prefix].absent.add(peer)

        for prefix, claims in self.foreign.items():
            for peer in gone & claims.keys():
                del claims[peer]
                self.foreign_dirty.add(prefix)

    # -- judging -----------------------------------------------------------

    @property
    def warming_up(self) -> bool:
        return self.started is None or self.now - self.started < self.settings.warmup

    def tick(self) -> list[tuple[Event, str]]:
        """Judge what changed since the last call. Returns (event, change)
        pairs, where change is opened, updated or closed."""
        self.changed = {}

        for event, outcome, note in self.pending:
            if event.id in self.open:
                self._close(event, outcome, note)

        self.pending = []
        self._judge_losses()

        if not self.warming_up:
            self._judge_origins()

        self._judge_flaps()

        for event in list(self.open.values()):
            if event.kind != "flapping" and self.now - event.last_change >= self.settings.give_up:
                self._give_up(event)

        for key, event in list(self.closed_recently.items()):
            if self.now - (event.ended or 0) > self.settings.reopen_within:
                del self.closed_recently[key]

        return list(self.changed.values())

    def _mark(self, event: Event, change: str, note: str | None = None) -> None:
        event.updated = self.now
        previous = self.changed.get(event.id)

        if previous and previous[1] == "opened" and change == "updated":
            change = "opened"

        if note:
            self._note(event, note)

        self.changed[event.id] = (event, change)

    def _note(self, event: Event, text: str, at: float | None = None) -> None:
        if len(event.timeline) >= self.settings.max_timeline:
            # Keep how it started; drop from the middle.
            del event.timeline[self.settings.max_timeline // 2]

        event.timeline.append({"at": _iso(at or self.now), "text": text})

    def _start(self, key: tuple, event: Event) -> tuple[Event, str]:
        """Open an event, or carry on with the same one if it only just
        ended."""
        again = self.closed_recently.pop(key, None)

        if again is not None:
            again.ended = again.outcome = None
            self._note(again, "It happened again.")
            event, change = again, "updated"
        else:
            change = "opened"

        self.open[event.id] = event
        self.by_key[key] = event
        return event, change

    def _close(self, event: Event, outcome: str, note: str) -> None:
        event.ended = self.now
        event.outcome = outcome
        self.open.pop(event.id, None)

        for key in [k for k, e in self.by_key.items() if e is event]:
            del self.by_key[key]

            if outcome in ("restored", "reverted"):
                self.closed_recently[key] = event

        self._mark(event, "closed", note)

    def _give_up(self, event: Event) -> None:
        if event.kind == "visibility_loss":
            for prefix in event.open_prefixes:
                self.loss_event.pop(prefix, None)

                if prefix in self.losses:
                    self.losses[prefix].told = True
            return self._close(event, "not_restored", "No change for six hours. Closed as not restored.")

        for prefix in event.open_prefixes:
            self.adopted[(prefix, event.other_asn)] = self.now
            self.foreign.pop(prefix, None)
            self.sample_path.pop(prefix, None)

        self._close(event, "settled", "Still announced after six hours. Treated as the usual origin from now on.")

    # -- losses ------------------------------------------------------------

    def _judge_losses(self) -> None:
        settings = self.settings
        now = self.now
        lost: dict[int, list[str]] = defaultdict(list)
        back: dict[str, tuple[Event, list[str]]] = {}
        shifted: dict[str, Event] = {}

        for prefix in list(self.dirty):
            peers = self.withdrawn.get(prefix)

            if not peers:
                self.withdrawn.pop(prefix, None)

            loss = self.losses.get(prefix)

            if loss is None:
                usual = self._usual(prefix)

                if usual is None or usual[1] < settings.min_usual_peers or usual[0] in BEACON_ORIGINS:
                    self.dirty.discard(prefix)
                    continue

                if len(peers or ()) < settings.loss_share * usual[1]:
                    self.dirty.discard(prefix)
                    continue

                loss = self.losses[prefix] = _Loss(now, usual[0], usual[1])

            gone = len(peers or ())
            voters = loss.usual - len(loss.absent)
            event = self.loss_event.get(prefix)

            # Opening an event needs many voters. Following one that is open
            # must also work with the few a gap may have left.
            if voters < (settings.min_usual_peers if event is None else 10):
                self.dirty.discard(prefix)  # too few left to say anything
            elif gone < settings.restored_share * voters or (event is None and gone < settings.loss_share * voters):
                self.dirty.discard(prefix)
                del self.losses[prefix]

                if event is not None:
                    del self.loss_event[prefix]
                    back.setdefault(event.id, (event, []))[1].append(prefix)
            elif event is not None:
                self.dirty.discard(prefix)
                before = event.prefixes[prefix]
                event.prefixes[prefix] = (gone, before[1], before[2])

                if gone > event.peers:
                    event.peers, event.peers_usual = gone, loss.usual

                if abs(gone - before[0]) >= 0.1 * loss.usual:
                    shifted[event.id] = event
            elif loss.told:
                self.dirty.discard(prefix)
            elif now - loss.since >= settings.loss_hold and not self.warming_up:
                self.dirty.discard(prefix)
                lost[loss.asn].append(prefix)
            # Otherwise it stays dirty: the timer has to be looked at again.

        for event, prefixes in back.values():
            self._losses_back(event, prefixes)

        for asn, prefixes in lost.items():
            self._losses_open(asn, prefixes)

        for event in shifted.values():
            if event.id not in self.changed and event.ended is None:
                self._mark(event, "updated")

    def _losses_open(self, asn: int, prefixes: list[str]) -> None:
        key = ("visibility_loss", asn)
        event = self.by_key.get(key)
        first = min(self.losses[p].since for p in prefixes)
        change = "updated"

        if event is not None and first - event.last_loss > self.settings.loss_together:
            # A new outage at a network that already had one going on.
            del self.by_key[key]
            event = None

        if event is None:
            event, change = self._start(
                key,
                Event(new_event_id(), "visibility_loss", asn, started=first, updated=self.now,
                      prefixes_usual=max(self.usual_count.get(asn, 0), len(prefixes))),
            )

        if change == "opened":
            widest = max(prefixes, key=lambda p: len(self.withdrawn.get(p, ())))
            event.spread = spread_of(widest, self.withdrawn[widest])
            event.started = min(event.started, min(self.withdrawn[widest].values()))
            self._note(event, "First withdrawals.", event.started)

        for prefix in prefixes:
            gone, usual = len(self.withdrawn.get(prefix, ())), self.losses[prefix].usual
            covering = self.covering(prefix)
            event.prefixes[prefix] = (gone, usual, covering[0] if covering else None)
            event.open_prefixes.add(prefix)
            self.loss_event[prefix] = event

            if gone > event.peers:
                event.peers, event.peers_usual = gone, usual

        event.last_change = event.last_loss = self.now
        event.peak = max(event.peak, len(event.open_prefixes))
        dark = [p for p in event.open_prefixes if event.prefixes[p][2] is None]
        event.dark_peak = max(event.dark_peak, len(dark))
        event.dark_addresses = max(event.dark_addresses, _addresses(dark))
        event.severity = _loss_severity(event)
        self._mark(event, change, f"{_count(len(prefixes), 'prefix')} lost, {len(event.open_prefixes)} in total.")

    def _losses_back(self, event: Event, prefixes: list[str]) -> None:
        for prefix in prefixes:
            event.open_prefixes.discard(prefix)
            event.prefixes[prefix] = (0, *event.prefixes[prefix][1:])

        event.last_change = self.now

        if event.open_prefixes:
            self._mark(event, "updated", f"{_count(len(prefixes), 'prefix')} restored, {len(event.open_prefixes)} still missing.")
        else:
            self._close(event, "restored", f"All {len(event.prefixes)} prefixes restored." if len(event.prefixes) > 1 else "Restored.")

    # -- origins -----------------------------------------------------------

    def _judge_origins(self) -> None:
        settings = self.settings
        touched: dict[str, tuple[Event, str, list[str]]] = {}

        for prefix in self.foreign_dirty:
            claims = self.foreign.get(prefix)
            by_origin: dict[int, list[str]] = defaultdict(list)

            for peer, (origin, _) in (claims or {}).items():
                by_origin[origin].append(peer)

            if not claims:
                self.foreign.pop(prefix, None)
                self.sample_path.pop(prefix, None)

            owner = self._owner(prefix)
            known = {e.other_asn for e in self.open.values() if e.kind == "origin_change" and prefix in e.open_prefixes} if self.open else set()

            for origin in known | set(by_origin):
                peers = by_origin.get(origin, [])
                event = next((e for e in self.open.values() if e.kind == "origin_change" and e.other_asn == origin and prefix in e.open_prefixes), None)

                if event is not None:
                    self._origin_moved(event, prefix, peers, touched)
                elif (
                    owner is not None
                    and len(peers) >= settings.origin_min_peers
                    and len({self.peer_asn.get(p) for p in peers}) >= settings.origin_min_peer_asns
                    and len({p.partition(" ")[0] for p in peers}) >= settings.origin_min_collectors
                    and is_public_asn(origin)
                    and owner not in BEACON_ORIGINS
                    and not is_measurement(prefix)
                ):
                    self._origin_new(prefix, origin, owner, peers, touched)

        self.foreign_dirty.clear()

        if self.rpki_changed:
            self.rpki_changed = False
            self._recheck_rpki(touched)

        for event, change, notes in touched.values():
            if not event.open_prefixes:
                self._close(event, "reverted", "Most peers no longer see it.")
                continue

            event.severity = self._origin_severity(event)
            self._mark(event, change, " ".join(notes[:3]) or None)

    def _recheck_rpki(self, touched: dict) -> None:
        for event in self.open.values():
            if event.kind != "origin_change":
                continue

            before = _worst_rpki(event)

            for prefix in event.open_prefixes:
                event.rpki[prefix] = self.reference.rpki.validate(prefix, event.other_asn)[0]

            after = _worst_rpki(event)

            if after != before:
                note = {
                    "valid": "RPKI status changed to valid.",
                    "not_found": "RPKI status changed to not found.",
                    "invalid_length": "RPKI status changed to invalid (prefix too specific).",
                    "invalid_origin": "RPKI status changed to invalid (wrong origin AS).",
                }[after]
                touched.setdefault(event.id, (event, "updated", []))[2].insert(0, note)

    def _origin_new(self, prefix: str, origin: int, owner: int, peers: list[str], touched: dict) -> None:
        state = self.reference.rpki.validate(prefix, origin)[0]

        if state == "valid" and self._usual(prefix) is None:
            return  # a new, authorised piece of a larger block is not an event

        usual = self._usual(prefix)

        if state != "invalid_origin" and usual and len(peers) < self.settings.usual_origin_share * usual[1]:
            return  # too few peers, and RPKI doesn't reject it

        key = ("origin_change", origin, owner)
        event = self.by_key.get(key)
        change = "updated"
        since = {peer: self.foreign[prefix][peer][1] for peer in peers}

        if event is None:
            event, change = self._start(
                key,
                Event(new_event_id(), "origin_change", owner, other_asn=origin, started=min(since.values()),
                      updated=self.now, prefixes_usual=self.usual_count.get(owner, 0)),
            )

        if change == "opened":
            event.path = self.sample_path.get(prefix, {}).get(origin, [])
            event.spread = spread_of(prefix, since)
            self._note(event, "First announcement.", event.started)

        covering = self.covering(prefix)
        event.prefixes[prefix] = (len(peers), usual[1] if usual else 0, covering[0] if covering else None)
        event.open_prefixes.add(prefix)
        event.rpki[prefix] = state
        self.wants_rpki = self.wants_rpki or state == "invalid_origin"
        event.peak = max(event.peak, len(event.open_prefixes))
        event.peers = max(event.peers, len(peers))
        event.last_change = self.now
        entry = touched.setdefault(event.id, (event, change, []))
        entry[2].append(f"AS{origin} announces {prefix}.")

    def _origin_moved(self, event: Event, prefix: str, peers: list[str], touched: dict) -> None:
        before = event.prefixes[prefix]
        event.prefixes[prefix] = (len(peers), *before[1:])
        event.peers = max(event.peers, len(peers))

        if len(peers) < self.settings.origin_gone_peers:
            event.open_prefixes.discard(prefix)
            event.last_change = self.now
            touched.setdefault(event.id, (event, "updated", []))[2].append(f"{prefix} is no longer announced by AS{event.other_asn}.")
        elif abs(len(peers) - before[0]) >= max(10, 0.2 * before[0]):
            event.last_change = self.now
            touched.setdefault(event.id, (event, "updated", []))[2].append(f"{prefix} is now seen by {len(peers)} peers.")

    def _origin_severity(self, event: Event) -> str:
        if "invalid_origin" in event.rpki.values():
            return "high" if event.peers >= 50 else "medium"

        # A piece of a larger block, with no RPKI against it, is usually a
        # customer of the owner.
        pieces = all(self._usual(prefix) is None for prefix in event.prefixes)

        if pieces or self.same_operator(event.asn, event.other_asn) or set(event.rpki.values()) == {"valid"}:
            return "low"

        return "medium" if event.peers >= 100 else "low"

    def same_operator(self, a: int | None, b: int | None) -> bool:
        """Do the registered names suggest one company? A hint, not proof."""
        first, second = (self.reference.networks.get(asn or 0) for asn in (a, b))

        if first is None or second is None:
            return False

        def words(network) -> list[str]:
            text = "".join(c if c.isalnum() else " " for c in network.name.lower())
            return [w for w in text.split() if w not in GENERIC_WORDS and len(w) > 1]

        left, right = words(first), words(second)
        return bool(left and right) and (left == right or (len(left) > 1 and left[:2] == right[:2]))

    # -- flapping ----------------------------------------------------------

    def _judge_flaps(self) -> None:
        settings = self.settings
        now = self.now

        if now - self.flap_started >= settings.flap_bucket:
            flaps, self.flaps = self.flaps, {}
            self.flap_started = now
            by_origin: dict[int, list[tuple[str, int, int, int]]] = defaultdict(list)

            for prefix, counts in flaps.items():
                noisy = [peer for peer, n in counts.items() if n >= settings.flap_min_withdrawals]
                usual = self._usual(prefix)

                if (
                    usual is None
                    or usual[1] < settings.min_usual_peers
                    or usual[0] in BEACON_ORIGINS
                    or prefix in self.loss_event  # already part of a visibility_loss event
                    or len(noisy) < max(settings.flap_min_peers, settings.flap_min_share * usual[1])
                    or len({self.peer_asn.get(p) for p in noisy}) < settings.flap_min_peer_asns
                ):
                    continue

                by_origin[usual[0]].append((prefix, len(noisy), usual[1], max(counts.values())))

            if not self.warming_up:
                for asn, prefixes in by_origin.items():
                    self._flapping(asn, prefixes)

        for event in list(self.open.values()):
            if event.kind == "flapping" and now - event.last_change >= settings.flap_quiet:
                self._close(event, "settled", "No flapping for 20 minutes.")

    def _flapping(self, asn: int, prefixes: list[tuple[str, int, int, int]]) -> None:
        key = ("flapping", asn)
        event = self.by_key.get(key)
        change = "updated"

        if event is None:
            event, change = self._start(
                key,
                Event(new_event_id(), "flapping", asn, started=self.now - self.settings.flap_bucket,
                      updated=self.now, prefixes_usual=self.usual_count.get(asn, 0)),
            )

        for prefix, noisy, usual, _ in prefixes:
            event.prefixes[prefix] = (noisy, usual, None)

            if noisy > event.peers:
                event.peers, event.peers_usual = noisy, usual

        event.peak = max(event.peak, len(prefixes))
        event.last_change = self.now
        event.severity = "medium" if event.peak >= 20 else "low"
        most = max(times for *_, times in prefixes)
        self._mark(event, change, f"{_count(len(prefixes), 'prefix')} withdrawn up to {most} times in 10 minutes.")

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
        listed = sorted(event.open_prefixes or event.prefixes)[: self.settings.max_prefixes_listed]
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
            "prefixes": listed,
            "prefix_count": len(event.prefixes),
            "prefixes_usual": event.prefixes_usual,
            "peers": event.peers,
            # Where each listed prefix stands: how many peers take
            # part right now, how many normally carry it, and the broader
            # route that still covers it, if any.
            "now": [
                {"prefix": p, "peers": event.prefixes[p][0], "peers_usual": event.prefixes[p][1], "covered_by": event.prefixes[p][2]}
                for p in listed
            ],
            "timeline": event.timeline,
        }

        if event.kind == "visibility_loss":
            body["prefixes_gone"] = len(event.open_prefixes)
            body["prefixes_gone_peak"] = event.peak
            body["prefixes_dark_peak"] = event.dark_peak
            body["addresses_dark"] = event.dark_addresses

        if event.kind != "origin_change":
            # The baseline is hours old, so slightly more can turn up.
            body["peers_usual"] = max(event.peers_usual, event.peers)

        if event.kind == "origin_change":
            states = Counter(event.rpki.values())
            body["new_origin"] = self.network(event.other_asn)
            body["rpki"] = _worst_rpki(event)
            body["rpki_checked_at"] = _iso(self.reference.rpki.fetched_at or None)
            body["rpki_counts"] = dict(states)
            body["same_operator_hint"] = self.same_operator(event.asn, event.other_asn)
            body["as_path"] = [self.network(asn) for asn in collapse(event.path)]

        body["summary"] = summarise(body)
        return body


def _worst_rpki(event: Event) -> str:
    return max(event.rpki.values(), key=("valid", "not_found", "invalid_length", "invalid_origin").index)


def _addresses(prefixes: Iterable[str]) -> int:
    """IPv4 addresses in these prefixes. IPv6 space is too uneven to count."""
    networks = [n for n in map(ipaddress.ip_network, prefixes) if n.version == 4]
    return sum(n.num_addresses for n in ipaddress.collapse_addresses(networks))


def _loss_severity(event: Event) -> str:
    dark, usual = event.dark_peak, max(event.prefixes_usual, 1)

    if not dark:
        return "low"  # a broader route still covers all of it

    share = dark / usual

    if dark >= 200 or (dark >= 10 and share >= 0.5) or event.dark_addresses >= 1_000_000:
        return "high"

    if dark >= usual or dark >= 20 or (dark >= 3 and share >= 0.5) or event.dark_addresses >= 65_536:
        return "medium"

    return "low"


def collapse(path: list[int]) -> list[int]:
    """The path without prepending: repeated hops counted once."""
    return [asn for index, asn in enumerate(path) if index == 0 or asn != path[index - 1]]


def _count(number: int, noun: str) -> str:
    plural = {"prefix": "prefixes"}.get(noun, noun + "s")
    return f"{number:,} {noun if number == 1 else plural}"


def summarise(event: dict) -> str:
    """The event in one sentence."""
    name = event["network"]["name"]
    other = (event.get("new_origin") or {}).get("name")

    if name == other:
        # One company with two AS numbers, so show the numbers to tell them apart.
        name = f"{name} (AS{event['network']['asn']})"
        other = f"{other} (AS{event['new_origin']['asn']})"

    if event["kind"] == "visibility_loss":
        peak, dark, usual = event["prefixes_gone_peak"], event["prefixes_dark_peak"], event["prefixes_usual"]
        back = event["outcome"] == "restored"

        if not dark:
            ending = "now restored" if back else "but broader routes still cover them"
            one = "now restored" if back else "but a broader route still covers it"
            what = "its only prefix" if usual <= 1 else (
                f"all {_count(usual, 'prefix')}" if peak >= usual else f"{peak:,} of its {_count(usual, 'prefix')}"
            )
            return f"{name} withdrew {what}, {ending if peak > 1 else one}."

        what = "its only prefix" if usual <= 1 else (
            f"all {_count(usual, 'prefix')}" if dark >= usual else f"{dark:,} of its {_count(usual, 'prefix')}"
        )
        return f"{name} lost {what}" + (", now restored." if back else ".")

    if event["kind"] == "origin_change":
        count, states = event["prefix_count"], event["rpki_counts"]
        verdict = {
            "invalid_origin": "RPKI invalid (wrong origin AS).",
            "invalid_length": "RPKI invalid (prefix too specific).",
            "valid": "RPKI valid.",
            "not_found": "No RPKI record.",
        }[event["rpki"]]

        if event["rpki"] == "invalid_origin" and len(states) > 1:
            verdict = f"RPKI invalid for {states['invalid_origin']:,} of them."

        verb = "announced" if event["status"] == "closed" and event["outcome"] == "reverted" else "is announcing"
        return f"{other} {verb} {_count(count, 'prefix')} normally announced by {name.rstrip('.')}. {verdict}"

    verb = "had" if event["status"] == "closed" else "has"
    return f"{name} {verb} {_count(event['prefix_count'], 'prefix')} flapping."


def run(detector: Detector, messages: Iterable[dict], interval: float = 5.0):
    """Drive a detector from message time. Used by scripts/replay.py."""
    next_tick = None

    for message in messages:
        detector.process(message)

        if next_tick is None:
            next_tick = detector.now + interval
        elif detector.now >= next_tick:
            next_tick = detector.now + interval
            yield from detector.tick()
