"""Reads RIS Live and publishes every message to Kafka.

Several connections share the work, each with its own collectors. A single one
can't always keep up over a long distance: it falls minutes behind and is then
disconnected for being slow.
"""

from pathlib import Path
import sys
import threading
import time

PROJECT_ROOT = Path(__file__).resolve().parents[1]

sys.path.insert(
    0,
    str(PROJECT_ROOT / "src"),
)

from interdomain.config import RIPE_CONNECTIONS
from interdomain.ingestion.backoff import backoff_delay
from interdomain.ingestion.ripe_client import RipeRisClient, list_hosts, split_hosts
from interdomain.streaming.kafka import (
    DeliveryStats,
    create_producer,
    produce_bgp_event,
)

REPORT_SECONDS = 30


def gap_message(hosts: list[str], now: float) -> dict:
    """Tells the detector that nothing it knows about these collectors can be
    trusted: their routes may have changed while we were not listening."""
    return {"type": "INTERDOMAIN_GAP", "timestamp": now, "hosts": hosts}


def listen(hosts: list[str], producer, stats: DeliveryStats, stop: threading.Event) -> None:
    client = RipeRisClient(hosts)
    failures = 0
    connected_before = False

    while not stop.is_set():
        try:
            client.connect()

            if connected_before:
                produce_bgp_event(producer, gap_message(hosts, time.time()), on_delivery=stats.on_delivery)

            connected_before = True
            print(f"Listening to {len(hosts)} collectors: {', '.join(h.partition('.')[0] for h in hosts)}")

            for event in client.messages():
                # A message arrived, so the connection is healthy again.
                failures = 0
                produce_bgp_event(producer, event, on_delivery=stats.on_delivery)

                if stop.is_set():
                    break

        except Exception as exc:
            delay = backoff_delay(failures)
            failures += 1
            print(f"Connection for {hosts[0]} and others: {exc!r}. Reconnecting in {delay:.1f}s")
            stop.wait(delay)

        finally:
            client.close()


def wait_for_hosts() -> list[str]:
    failures = 0

    while True:
        try:
            return list_hosts()
        except Exception as exc:
            delay = backoff_delay(failures)
            failures += 1
            print(f"Can't list collectors: {exc!r}. Trying again in {delay:.1f}s")
            time.sleep(delay)


def main():
    producer = create_producer()
    stats = DeliveryStats()
    stop = threading.Event()
    groups = split_hosts(wait_for_hosts(), RIPE_CONNECTIONS)
    threads = [
        threading.Thread(target=listen, args=(group, producer, stats, stop), daemon=True) for group in groups
    ]

    for thread in threads:
        thread.start()

    delivered = 0

    try:
        while True:
            time.sleep(REPORT_SECONDS)
            print(
                f"{(stats.delivered - delivered) / REPORT_SECONDS:,.0f} msg/s | "
                f"confirmed {stats.delivered:,} | failed {stats.failed:,}"
            )
            delivered = stats.delivered

    except KeyboardInterrupt:
        print("\nStopping producer.")

    stop.set()

    for thread in threads:
        thread.join(timeout=5)

    # flush() waits for outstanding messages and fires their callbacks;
    # it returns how many are still unconfirmed after the timeout.
    unconfirmed = producer.flush(10)
    print(f"Stopped. Confirmed {stats.delivered:,} | failed {stats.failed:,} | unconfirmed {unconfirmed}")


if __name__ == "__main__":
    main()
