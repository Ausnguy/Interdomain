"""Reads BGP updates from Kafka, detects events and publishes them."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
import sys
import time

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

import psycopg
from confluent_kafka import KafkaError

from interdomain.config import DETECTOR_WARMUP_SECONDS, REFERENCE_DIR
from interdomain.processing.detector import Detector, Settings
from interdomain.processing.reference import (
    RPKI_MAX_AGE_SECONDS,
    Reference,
    download_stale,
    fetch_rpki,
    load_reference,
)
from interdomain.shutdown import stop_on_sigterm
from interdomain.storage.events import (
    heartbeat,
    interrupt_open_events,
    publish_pulse,
    store_changes,
    store_reference,
)
from interdomain.storage.postgres import connect
from interdomain.streaming.kafka import create_detector_consumer, decode_bgp_event

TICK_SECONDS = 5
REFERENCE_CHECK_SECONDS = 900
# At most this often, even when a suspicious origin asks for the newest data.
RPKI_MIN_SECONDS = 120
PULSE_SECONDS = 1
MAX_UNSENT_CHANGES = 5_000


def utc(timestamp: float) -> datetime:
    return datetime.fromtimestamp(timestamp, timezone.utc)


def newer_reference() -> Reference | None:
    """Runs in the background. None when there is nothing new to read."""
    return load_reference(REFERENCE_DIR) if download_stale(REFERENCE_DIR) else None


class Publisher:
    """Holds changes until Postgres takes them, so an outage delays events
    instead of losing them."""

    def __init__(self):
        self.conn = None
        self.unsent: list[tuple[dict, list[str], str, dict | None]] = []

    def run(self, action) -> bool:
        try:
            if self.conn is None or self.conn.closed:
                self.conn = connect()

            action(self.conn)
            return True

        except psycopg.OperationalError as exc:
            print(f"Postgres unavailable: {exc}")

            if self.conn is not None:
                self.conn.close()

            self.conn = None
            return False

    def add(self, changes) -> None:
        self.unsent.extend(changes)

        if len(self.unsent) > MAX_UNSENT_CHANGES:
            dropped = len(self.unsent) - MAX_UNSENT_CHANGES
            print(f"WARNING dropping the {dropped} oldest unsent changes")
            del self.unsent[:dropped]

        if self.unsent and self.run(lambda conn: store_changes(conn, self.unsent)):
            self.unsent = []


def main():
    stop_on_sigterm()
    print("Loading reference data (RIPE routes, AS names, RPKI)...")
    download_stale(REFERENCE_DIR)
    reference = load_reference(REFERENCE_DIR)
    reference.rpki = fetch_rpki(REFERENCE_DIR)
    detector = Detector(reference, Settings(warmup=DETECTOR_WARMUP_SECONDS), wall_clock=time.time)
    print(
        f"{len(reference.routes):,} prefixes, {len(reference.networks):,} networks, "
        f"{len(reference.rpki.roas):,} ROA prefixes. "
        f"Learning for {DETECTOR_WARMUP_SECONDS:g}s before publishing."
    )

    publisher = Publisher()

    while not publisher.run(interrupt_open_events):
        time.sleep(5)

    # Lookups on the site need these tables, so this is tried until it works.
    reference_stored = publisher.run(lambda conn: store_reference(conn, reference, detector.usual_count))
    reference_checked = time.monotonic()

    consumer = create_detector_consumer()
    background = ThreadPoolExecutor(1)
    refreshing = refreshing_rpki = None
    rpki_checked = time.monotonic()
    started_at = datetime.now(timezone.utc)
    last_tick = last_pulse = time.monotonic()
    peers: set[str] = set()
    counts = [0, 0, 0]  # messages, announced prefixes, withdrawn prefixes

    try:
        while True:
            for message in consumer.consume(num_messages=2000, timeout=0.25):
                if message.error() is not None:
                    if message.error().code() != KafkaError._PARTITION_EOF:
                        print(f"Kafka error: {message.error()}")
                    continue

                try:
                    update = decode_bgp_event(message.value())
                    detector.process(update)
                except Exception as exc:  # one bad message must not stop the feed
                    print(f"Skipping message at {message.offset():,}: {exc!r}")
                    continue

                counts[0] += 1
                counts[1] += sum(len(a.get("prefixes") or ()) for a in update.get("announcements") or ())
                counts[2] += len(update.get("withdrawals") or ())

            now = time.monotonic()

            if now - last_pulse >= PULSE_SECONDS:
                pulse = {
                    "at": utc(detector.now).isoformat() if detector.now else None,
                    "messages": counts[0],
                    "announcements": counts[1],
                    "withdrawals": counts[2],
                    "seconds": round(now - last_pulse, 2),
                }
                publisher.run(lambda conn: publish_pulse(conn, pulse))
                counts = [0, 0, 0]
                last_pulse = now

            if now - last_tick >= TICK_SECONDS:
                last_tick = now
                changes = [
                    (detector.describe(event), sorted(event.prefixes), change, event.spread)
                    for event, change in detector.tick()
                ]

                for body, _, change, _ in changes:
                    print(f"{change} {body['severity']} {body['id']}: {body['summary']}")

                publisher.add(changes)
                peers |= detector.tick_peers
                detector.tick_peers = set()
                publisher.run(
                    lambda conn: heartbeat(
                        conn,
                        started_at=started_at,
                        last_message_at=utc(detector.now) if detector.now else None,
                        warming_up=detector.warming_up,
                        reference_at=utc(detector.reference.built_at),
                        peers=len(peers),
                    )
                )

                if refreshing is not None and refreshing.done():
                    try:
                        if fresh := refreshing.result():
                            detector.set_reference(fresh)
                            reference_stored = False
                            print(f"New reference data, made {utc(fresh.built_at):%H:%M} UTC.")
                    except Exception as exc:
                        print(f"Reference refresh failed, keeping the old data: {exc!r}")

                    refreshing = fresh = None

                elif refreshing is None and now - reference_checked >= REFERENCE_CHECK_SECONDS:
                    reference_checked = now
                    refreshing = background.submit(newer_reference)

                if refreshing_rpki is not None and refreshing_rpki.done():
                    try:
                        detector.set_rpki(refreshing_rpki.result())
                    except Exception as exc:
                        print(f"RPKI refresh failed, keeping the old data: {exc!r}")

                    refreshing_rpki = None

                elif refreshing_rpki is None and now - rpki_checked >= (
                    RPKI_MIN_SECONDS if detector.wants_rpki else RPKI_MAX_AGE_SECONDS
                ):
                    rpki_checked = now
                    refreshing_rpki = background.submit(fetch_rpki, REFERENCE_DIR)

                if not reference_stored:
                    reference_stored = publisher.run(
                        lambda conn: store_reference(conn, detector.reference, detector.usual_count)
                    )

    except KeyboardInterrupt:
        print("\nStopping detector.")

    finally:
        consumer.close()
        background.shutdown(wait=False, cancel_futures=True)


if __name__ == "__main__":
    main()
