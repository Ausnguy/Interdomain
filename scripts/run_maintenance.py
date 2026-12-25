from pathlib import Path
import sys
import time

PROJECT_ROOT = Path(__file__).resolve().parents[1]

sys.path.insert(
    0,
    str(PROJECT_ROOT / "src"),
)

import psycopg

from interdomain.config import (
    RAW_RETENTION_HOURS,
    ROLLUP_RETENTION_DAYS,
)

from interdomain.shutdown import stop_on_sigterm
from interdomain.storage.postgres import (
    connect,
    delete_minute_stats_older_than,
    delete_stale_prefix_seen,
    drop_partitions_older_than,
    ensure_partitions,
    refresh_prefix_counts,
    try_maintenance_lock,
)
from interdomain.storage.events import delete_old_events
from interdomain.storage.maintenance import run_step


PREFIX_COUNTS_INTERVAL_SECONDS = 30
RETENTION_INTERVAL_SECONDS = 60
PARTITION_HOURS_AHEAD = 3


def run_retention(conn) -> None:
    # Each step is isolated: a failure in one must not skip the others.
    created = run_step(
        "Creating partitions",
        lambda: ensure_partitions(conn, PARTITION_HOURS_AHEAD),
        [],
    )
    dropped = run_step(
        "Dropping partitions",
        lambda: drop_partitions_older_than(conn, RAW_RETENTION_HOURS),
        [],
    )
    stats_deleted = run_step(
        "Deleting minute stats",
        lambda: delete_minute_stats_older_than(conn, ROLLUP_RETENTION_DAYS),
        0,
    )
    prefixes_deleted = run_step(
        "Deleting stale prefixes",
        lambda: delete_stale_prefix_seen(conn),
        0,
    )

    events_deleted = run_step(
        "Deleting old events",
        lambda: delete_old_events(conn),
        0,
    )

    print(
        f"Retention: created {created or 'no'} partitions, "
        f"dropped {dropped or 'no'} partitions, "
        f"deleted {stats_deleted:,} minute rows, "
        f"{prefixes_deleted:,} stale prefix rows "
        f"and {events_deleted:,} old events"
    )


def main():
    stop_on_sigterm()
    print(
        f"Maintenance: prefix counts every {PREFIX_COUNTS_INTERVAL_SECONDS}s; "
        f"raw events kept {RAW_RETENTION_HOURS:g} h, "
        f"minute stats kept {ROLLUP_RETENTION_DAYS:g} days."
    )

    conn = None
    last_retention = 0.0

    try:
        while True:
            try:
                if conn is None or conn.closed:
                    conn = connect()

                    # Only one maintenance process may run: two would race to
                    # create and drop the same partitions.
                    if not try_maintenance_lock(conn):
                        print("Another maintenance process holds the lock; waiting...")
                        conn.close()
                        conn = None
                        time.sleep(PREFIX_COUNTS_INTERVAL_SECONDS)
                        continue

                started = time.monotonic()
                refresh_prefix_counts(conn)
                refresh_ms = (time.monotonic() - started) * 1000

                if time.monotonic() - last_retention >= RETENTION_INTERVAL_SECONDS:
                    print(f"Prefix counts refreshed in {refresh_ms:,.0f} ms")
                    run_retention(conn)
                    last_retention = time.monotonic()

            # LockNotAvailable subclasses OperationalError, so it comes first.
            except psycopg.errors.LockNotAvailable as exc:
                print(f"Partition drop deferred (lock busy): {exc}")

            except psycopg.OperationalError as exc:
                print(f"Maintenance skipped, Postgres unavailable: {exc}")

                if conn is not None:
                    conn.close()
                    conn = None

            time.sleep(PREFIX_COUNTS_INTERVAL_SECONDS)

    except KeyboardInterrupt:
        print("\nStopping maintenance.")

    finally:
        if conn is not None:
            conn.close()


if __name__ == "__main__":
    main()
