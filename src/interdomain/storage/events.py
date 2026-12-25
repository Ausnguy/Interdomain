"""Storage for detector output. Used only by the detector process."""

import json
from collections.abc import Iterable
from datetime import datetime, timezone

import psycopg

from interdomain.processing.reference import Reference

SEVERITY = {"low": 1, "medium": 2, "high": 3}
EVENT_CHANNEL = "interdomain_events"
PULSE_CHANNEL = "interdomain_pulse"
LOG_LOCK_KEY = 4_821_003
EVENT_RETENTION_DAYS = 30
LOG_RETENTION_DAYS = 7

UPSERT_EVENT = """
    INSERT INTO events (
        id, kind, severity, is_open, asn, other_asn, country,
        started_at, updated_at, ended_at, prefixes, body, spread
    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::cidr[], %s, %s)
    ON CONFLICT (id) DO UPDATE SET
        severity = EXCLUDED.severity,
        is_open = EXCLUDED.is_open,
        updated_at = EXCLUDED.updated_at,
        ended_at = EXCLUDED.ended_at,
        prefixes = EXCLUDED.prefixes,
        body = EXCLUDED.body,
        spread = COALESCE(EXCLUDED.spread, events.spread)
"""


def store_changes(
    conn: psycopg.Connection,
    changes: Iterable[tuple[dict, list[str], str, dict | None]],
) -> int:
    """Store (body, every prefix, change, spread) rows and wake the API, atomically.

    The notification carries only the log position. Payloads are capped at
    8000 bytes by Postgres, and a listener that was away can catch up from the
    log anyway.
    """
    last = 0

    with conn.transaction(), conn.cursor() as cur:
        # Clients resume from seq, so a lower one must never appear after a
        # higher one. During a restart two detectors can overlap for a moment.
        cur.execute("SELECT pg_advisory_xact_lock(%s)", (LOG_LOCK_KEY,))

        for body, prefixes, change, spread in changes:
            encoded = json.dumps(body)
            cur.execute(
                UPSERT_EVENT,
                (
                    body["id"],
                    body["kind"],
                    SEVERITY[body["severity"]],
                    body["status"] == "open",
                    body["network"]["asn"],
                    (body.get("new_origin") or {}).get("asn"),
                    body["network"]["country"],
                    body["started_at"],
                    body["updated_at"],
                    body["ended_at"],
                    prefixes,
                    encoded,
                    json.dumps(spread) if spread else None,
                ),
            )
            cur.execute(
                "INSERT INTO event_log (event_id, change, body) VALUES (%s, %s, %s) RETURNING seq",
                (body["id"], change, encoded),
            )
            last = cur.fetchone()[0]

        if last:
            cur.execute("SELECT pg_notify(%s, %s)", (EVENT_CHANNEL, str(last)))

    return last


def interrupt_open_events(conn: psycopg.Connection) -> int:
    """Close what a previous detector left open. Its state is gone, so this
    one cannot tell whether those events are still going on."""
    now = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")

    with conn.cursor() as cur:
        cur.execute("SELECT body, prefixes::text[] FROM events WHERE is_open")
        rows = cur.fetchall()

    changes = []

    for body, prefixes in rows:
        lasted = datetime.fromisoformat(now) - datetime.fromisoformat(body["started_at"])
        body.update(
            status="closed",
            outcome="interrupted",
            ended_at=now,
            updated_at=now,
            duration_seconds=int(lasted.total_seconds()),
        )
        body["timeline"].append({"at": now, "text": "Our detector restarted and lost track of this one."})
        changes.append((body, prefixes, "closed", None))

    if changes:
        store_changes(conn, changes)

    return len(changes)


def store_reference(conn: psycopg.Connection, reference: Reference, usual_count) -> None:
    """Replace the lookup tables in one transaction. Readers see the old rows
    until it commits."""
    with conn.transaction(), conn.cursor() as cur:
        cur.execute("CREATE TEMP TABLE new_networks (LIKE networks INCLUDING DEFAULTS) ON COMMIT DROP")

        with cur.copy("COPY new_networks (asn, name, handle, country, prefixes) FROM STDIN") as copy:
            for network in reference.networks.values():
                copy.write_row(
                    (network.asn, network.name, network.handle, network.country, usual_count.get(network.asn, 0))
                )

        cur.execute("DELETE FROM networks")
        cur.execute("INSERT INTO networks SELECT * FROM new_networks")

        cur.execute("CREATE TABLE routes_new (LIKE routes)")

        with cur.copy("COPY routes_new (prefix, origin_asn, peers) FROM STDIN") as copy:
            for prefix, origins in reference.routes.items():
                for asn, peers in origins.items():
                    copy.write_row((prefix, asn, peers))

        cur.execute("CREATE INDEX ON routes_new USING GIST (prefix inet_ops)")
        cur.execute("CREATE INDEX ON routes_new (origin_asn)")
        cur.execute("ANALYZE routes_new")
        # The API role's grant belongs to the table, so it has to move along.
        cur.execute("SELECT 1 FROM pg_roles WHERE rolname = 'interdomain_api'")

        if cur.fetchone():
            cur.execute("GRANT SELECT ON routes_new TO interdomain_api")

        cur.execute("SET LOCAL lock_timeout = '10s'")
        cur.execute("DROP TABLE routes")
        cur.execute("ALTER TABLE routes_new RENAME TO routes")


def heartbeat(
    conn: psycopg.Connection,
    *,
    started_at: datetime,
    last_message_at: datetime | None,
    warming_up: bool,
    reference_at: datetime,
    peers: int,
) -> None:
    conn.execute(
        """
        INSERT INTO detector_state
            (started_at, heartbeat_at, last_message_at, warming_up, reference_at, peers)
        VALUES (%s, NOW(), %s, %s, %s, %s)
        ON CONFLICT (only_row) DO UPDATE SET
            started_at = EXCLUDED.started_at,
            heartbeat_at = EXCLUDED.heartbeat_at,
            last_message_at = EXCLUDED.last_message_at,
            warming_up = EXCLUDED.warming_up,
            reference_at = EXCLUDED.reference_at,
            peers = EXCLUDED.peers
        """,
        (started_at, last_message_at, warming_up, reference_at, peers),
    )


def publish_pulse(conn: psycopg.Connection, pulse: dict) -> None:
    conn.execute("SELECT pg_notify(%s, %s)", (PULSE_CHANNEL, json.dumps(pulse)))


def delete_old_events(conn: psycopg.Connection) -> int:
    with conn.cursor() as cur:
        cur.execute(
            "DELETE FROM event_log WHERE logged_at < NOW() - make_interval(days => %s)",
            (LOG_RETENTION_DAYS,),
        )
        cur.execute(
            "DELETE FROM events WHERE NOT is_open AND started_at < NOW() - make_interval(days => %s)",
            (EVENT_RETENTION_DAYS,),
        )
        return cur.rowcount
