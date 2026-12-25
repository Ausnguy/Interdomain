"""Every SQL statement the public API runs."""

import ipaddress
from datetime import datetime

from interdomain.storage.events import SEVERITY

STATUS = """
    SELECT
        EXTRACT(EPOCH FROM NOW() - last_message_at)::float,
        EXTRACT(EPOCH FROM NOW() - heartbeat_at)::float,
        last_message_at, started_at, warming_up, reference_at, peers, recording_since
    FROM detector_state
"""

HOUR_TOTALS = """
    SELECT COALESCE(SUM(announcements), 0)::bigint, COALESCE(SUM(withdrawals), 0)::bigint, COUNT(DISTINCT minute)
    FROM bgp_minute_stats
    WHERE minute >= date_trunc('minute', NOW()) - INTERVAL '59 minutes'
"""

EVENT_TOTALS = """
    SELECT
        COUNT(*) FILTER (WHERE started_at >= date_trunc('minute', NOW()) - INTERVAL '59 minutes'),
        COUNT(*) FILTER (WHERE severity >= 2 AND started_at >= date_trunc('minute', NOW()) - INTERVAL '59 minutes'),
        COUNT(*) FILTER (WHERE is_open)
    FROM events
"""

ACTIVITY = """
    WITH minutes AS (
        SELECT generate_series(
            date_trunc('minute', NOW()) - make_interval(mins => %(minutes)s - 1),
            date_trunc('minute', NOW()),
            INTERVAL '1 minute'
        ) AS minute
    ), stats AS (
        SELECT minute, SUM(announcements)::bigint AS announced, SUM(withdrawals)::bigint AS withdrawn
        FROM bgp_minute_stats
        WHERE minute >= date_trunc('minute', NOW()) - make_interval(mins => %(minutes)s - 1)
        GROUP BY minute
    )
    SELECT minute, announced, withdrawn FROM minutes LEFT JOIN stats USING (minute) ORDER BY minute
"""


# How much of a network is affected, weighed by how much that is.
IMPACT = """
    severity DESC,
    COALESCE((body->>'prefixes_dark_peak')::float / GREATEST((body->>'prefixes_usual')::float, 1), 0)
        * ln(1 + (body->>'prefix_count')::float) DESC,
"""


def status(conn, feed_healthy: bool) -> dict:
    row = conn.execute(STATUS).fetchone()
    announced, withdrawn, minutes = conn.execute(HOUR_TOTALS).fetchone()
    recent, notable, still_open = conn.execute(EVENT_TOTALS).fetchone()

    if row is None:
        state, age = "offline", None
    else:
        age, heartbeat_age, *_ = row
        behind = max(age if age is not None else 1e9, heartbeat_age)
        state = "live" if behind < 30 else "delayed" if behind < 300 else "offline"

        if state == "live" and row[4]:
            state = "learning"

    return {
        "state": state,
        "feed_age_seconds": round(age, 1) if age is not None else None,
        "last_message_at": row[2] if row else None,
        "detector_started_at": row[3] if row else None,
        "reference_at": row[5] if row else None,
        "peers_heard": row[6] if row else 0,
        "recording_since": row[7] if row else None,
        "stream": "up" if feed_healthy else "down",
        "last_hour": {"announcements": announced, "withdrawals": withdrawn, "events": recent, "notable_events": notable, "minutes_heard": minutes},
        "open_events": still_open,
    }


def activity(conn, minutes: int) -> list[dict]:
    # A minute with no row is a gap in our data, not a quiet minute: null.
    return [
        {"minute": minute, "announcements": announced, "withdrawals": withdrawn}
        for minute, announced, withdrawn in conn.execute(ACTIVITY, {"minutes": minutes})
    ]


def marks(conn, minutes: int) -> list[dict]:
    """The events of the same window, small enough to draw all of them."""
    rows = conn.execute(
        """
        SELECT id, kind, body->>'severity', is_open, started_at, body->>'summary'
        FROM events
        WHERE started_at >= date_trunc('minute', NOW()) - make_interval(mins => %s - 1)
        ORDER BY severity DESC, started_at DESC
        LIMIT 400
        """,
        (minutes,),
    )
    return [
        {"id": i, "kind": kind, "severity": severity, "open": is_open, "started_at": at, "summary": summary}
        for i, kind, severity, is_open, at, summary in rows
    ]


def events(
    conn,
    *,
    kind: str | None = None,
    min_severity: str = "low",
    asn: int | None = None,
    prefix: str | None = None,
    country: str | None = None,
    is_open: bool | None = None,
    before: tuple[datetime, str] | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
    by_impact: bool = False,
    limit: int = 50,
) -> list[dict]:
    where = ["severity >= %(severity)s"]
    values: dict = {"severity": SEVERITY[min_severity], "limit": limit}

    if kind:
        where.append("kind = %(kind)s")
        values["kind"] = kind

    if asn is not None:
        where.append("(asn = %(asn)s OR other_asn = %(asn)s)")
        values["asn"] = asn

    if country:
        where.append("country = %(country)s")
        values["country"] = country

    if prefix:
        where.append("EXISTS (SELECT 1 FROM unnest(prefixes) AS p WHERE p && %(prefix)s::cidr)")
        values["prefix"] = prefix

    if is_open is not None:
        where.append("is_open = %(is_open)s")
        values["is_open"] = is_open

    if since:
        where.append("started_at >= %(since)s")
        values["since"] = since

    if until:
        where.append("started_at < %(until)s")
        values["until"] = until

    if before:
        where.append("(started_at, id) < (%(before_at)s, %(before_id)s)")
        values["before_at"], values["before_id"] = before

    rows = conn.execute(
        f"SELECT body FROM events WHERE {' AND '.join(where)} "
        f"ORDER BY {IMPACT if by_impact else ''} started_at DESC, id DESC LIMIT %(limit)s",
        values,
    )
    return [body for (body,) in rows]


def event(conn, event_id: str) -> dict | None:
    row = conn.execute("SELECT body, spread FROM events WHERE id = %s", (event_id,)).fetchone()
    return {**row[0], "spread": row[1]} if row else None


def network(conn, asn: int) -> dict | None:
    row = conn.execute("SELECT name, handle, country, prefixes FROM networks WHERE asn = %s", (asn,)).fetchone()

    if row is None:
        return None

    routes = conn.execute(
        "SELECT prefix::text, peers FROM routes WHERE origin_asn = %s ORDER BY prefix LIMIT 200", (asn,)
    ).fetchall()
    days = conn.execute(
        """
        SELECT started_at::date, COUNT(*), MAX(severity)
        FROM events
        WHERE (asn = %s OR other_asn = %s) AND started_at >= NOW() - INTERVAL '30 days'
        GROUP BY 1 ORDER BY 1
        """,
        (asn, asn),
    ).fetchall()
    names = {number: name for name, number in SEVERITY.items()}
    return {
        "asn": asn,
        "name": row[0],
        "handle": row[1],
        "country": row[2],
        "prefix_count": row[3],
        "prefixes": [{"prefix": prefix, "peers_usual": peers} for prefix, peers in routes],
        "days": [{"date": day, "events": count, "severity": names[worst]} for day, count, worst in days],
    }


def prefix_origins(conn, prefix: str) -> list[dict]:
    """Every known route covering the prefix, most specific first."""
    rows = conn.execute(
        """
        SELECT routes.prefix::text, origin_asn, peers, name, country
        FROM routes LEFT JOIN networks ON networks.asn = origin_asn
        WHERE prefix >>= %s::inet AND masklen(prefix) >= 8
        ORDER BY masklen(prefix) DESC, peers DESC
        LIMIT 50
        """,
        (prefix,),
    )
    return [
        {
            "prefix": covering,
            "peers_usual": peers,
            "network": {"asn": asn, "name": name or f"AS{asn}", "country": country},
        }
        for covering, asn, peers, name, country in rows
    ]


def search(conn, text: str) -> list[dict]:
    """Networks by AS number or name; an IP address or prefix finds whoever
    announces it."""
    text = text.strip()
    number = text[2:] if text[:2].upper() == "AS" else text

    if number.isascii() and number.isdigit() and int(number) <= 4294967295:
        rows = conn.execute(
            "SELECT asn, name, country, prefixes FROM networks WHERE asn = %s", (int(number),)
        ).fetchall()
        return [_network_hit(row) for row in rows]

    if ("." in text or ":" in text) and "%" not in text:
        try:
            wanted = str(ipaddress.ip_network(text, strict=False))
        except ValueError:
            wanted = None

        if wanted:
            hits, seen = [], set()

            for route in prefix_origins(conn, wanted):
                asn = route["network"]["asn"]

                if asn not in seen:
                    seen.add(asn)
                    hits.append({"type": "route", **route})

            return hits[:8]

    if len(text) < 2:
        return []

    pattern = text.lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    rows = conn.execute(
        """
        SELECT asn, name, country, prefixes FROM networks
        WHERE lower(name) LIKE %(start)s OR lower(handle) LIKE %(start)s OR lower(name) LIKE %(word)s
        ORDER BY (lower(name) LIKE %(start)s) DESC, prefixes DESC
        LIMIT 8
        """,
        {"start": pattern + "%", "word": "% " + pattern + "%"},
    ).fetchall()
    return [_network_hit(row) for row in rows]


def _network_hit(row) -> dict:
    return {
        "type": "network",
        "network": {"asn": row[0], "name": row[1], "country": row[2]},
        "prefix_count": row[3],
    }
