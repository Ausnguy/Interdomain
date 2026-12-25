"""Origin tracking for hijack detection.

The origin of a route is the last AS in its AS path: the network that claims to
own the prefix. If a prefix that has long been announced by one origin is
suddenly announced by another, that is either a legitimate change or a hijack,
so it is worth an alert.

Everything here is pure and in-memory. The consumer looks up what is already
known for the prefixes in a batch, passes it to detect_origin_alerts, and
writes the alerts and the updated origins in the same transaction as the raw
rows.
"""

import ipaddress
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Iterable

# A previously seen origin only counts as the "real" one once it has been
# around this long. This also keeps a freshly started detector quiet while it
# learns what is normal.
ESTABLISHED_AFTER = timedelta(minutes=30)

# A prefix announced by two origins at the same time is a MOAS conflict. If
# the old origin has gone quiet, it is an origin change instead.
ACTIVE_WITHIN = timedelta(minutes=15)

# Origins not seen for longer than this are history, not a baseline.
LOOKBACK = timedelta(hours=24)


def flatten_path(path: Any) -> list[int] | None:
    # RIS paths can contain AS_SETs as nested lists, e.g. [64500, [64501, 64502]].
    # BIGINT[] cannot hold nested lists, so set members are inlined.
    if not path:
        return None

    flat: list[int] = []

    for hop in path:
        if isinstance(hop, list):
            flat.extend(int(asn) for asn in hop)
        else:
            flat.append(int(hop))

    return flat


def origin_asn(path: Any) -> int | None:
    """The single AS that originated the route, or None if there isn't one.

    Must be given the path as received, before flatten_path: a trailing
    AS_SET (an aggregate) has no single origin, and flattening it would make
    one of its members look like the origin.
    """
    if not path:
        return None

    last = path[-1]

    if isinstance(last, list):
        return None

    try:
        return int(last)
    except (TypeError, ValueError):
        return None


def canonical_prefix(prefix: str) -> str | None:
    """The spelling Postgres uses for a cidr, or None if it isn't one."""
    try:
        return str(ipaddress.ip_network(prefix, strict=False))
    except ValueError:
        return None


@dataclass
class OriginObservation:
    prefix: str
    origin_asn: int
    first_seen: datetime
    last_seen: datetime
    # Context from the first announcement, kept so an alert can show it.
    collector: str | None
    peer_asn: int | None
    path: list[int]


@dataclass
class OriginAlert:
    kind: str  # 'moas' or 'origin_change'
    prefix: str
    new_origin: int
    known_origins: list[int]
    observed_at: datetime
    collector: str | None
    peer_asn: int | None
    path: list[int]


# What the database already holds: prefix -> origin -> (first_seen, last_seen).
KnownOrigins = dict[str, dict[int, tuple[datetime, datetime]]]


def observe_origins(rows: Iterable[dict[str, Any]]) -> list[OriginObservation]:
    """One observation per (prefix, origin) in a batch, from announcements."""
    seen: dict[tuple[str, int], OriginObservation] = {}

    for row in rows:
        if row.get("event_type") != "announcement":
            continue

        origin = origin_asn(row.get("path"))
        prefix = canonical_prefix(row["prefix"])

        if origin is None or prefix is None:
            continue

        observed = row["observed_at"]
        current = seen.get((prefix, origin))

        if current is None:
            peer_asn = row.get("peer_asn")

            seen[(prefix, origin)] = OriginObservation(
                prefix=prefix,
                origin_asn=origin,
                first_seen=observed,
                last_seen=observed,
                collector=row.get("collector"),
                peer_asn=int(peer_asn) if peer_asn not in (None, "") else None,
                path=flatten_path(row.get("path")) or [],
            )
            continue

        if observed > current.last_seen:
            current.last_seen = observed

        if observed < current.first_seen:
            current.first_seen = observed

    return sorted(seen.values(), key=lambda obs: (obs.prefix, obs.origin_asn))


def detect_origin_alerts(
    observations: Iterable[OriginObservation],
    known: KnownOrigins,
) -> list[OriginAlert]:
    """Alerts for origins that are new for a prefix that already has a baseline.

    Only the first sighting of a (prefix, origin) pair can alert: afterwards
    the pair is in `known`, so a hijack that lasts an hour alerts once.
    """
    alerts = []

    for obs in observations:
        origins = known.get(obs.prefix, {})

        if obs.origin_asn in origins:
            continue

        established = {
            asn: (first, last)
            for asn, (first, last) in origins.items()
            if first <= obs.first_seen - ESTABLISHED_AFTER
            and last >= obs.first_seen - LOOKBACK
        }

        if not established:
            continue

        concurrent = any(
            last >= obs.first_seen - ACTIVE_WITHIN
            for _, last in established.values()
        )

        alerts.append(
            OriginAlert(
                kind="moas" if concurrent else "origin_change",
                prefix=obs.prefix,
                new_origin=obs.origin_asn,
                known_origins=sorted(established),
                observed_at=obs.first_seen,
                collector=obs.collector,
                peer_asn=obs.peer_asn,
                path=obs.path,
            )
        )

    return alerts
