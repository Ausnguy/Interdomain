"""Reads RIS Live and publishes every message to Kafka.

Several connections share the work, each with its own collectors. A single one
can't always keep up over a long distance: it falls minutes behind and is then
disconnected for being slow.
"""

import multiprocessing
from pathlib import Path
import sys
import time

PROJECT_ROOT = Path(__file__).resolve().parents[1]

sys.path.insert(
    0,
    str(PROJECT_ROOT / "src"),
)

from interdomain.config import RIPE_CONNECTIONS
from interdomain.ingestion.backoff import backoff_delay
from interdomain.ingestion.ripe_client import RipeRisClient, list_hosts, split_hosts
from interdomain.shutdown import stop_on_sigterm
from interdomain.streaming.kafka import (
    DeliveryStats,
    create_producer,
    produce_bgp_event,
)

REPORT_SECONDS = 60


def gap_message(hosts: list[str], now: float) -> dict:
    """Tells the detector that nothing it knows about these collectors can be
    trusted: their routes may have changed while we were not listening."""
    return {"type": "INTERDOMAIN_GAP", "timestamp": now, "hosts": hosts}


def listen(hosts: list[str]) -> None:
    """One connection, in its own process: four of them in threads spend most
    of their time waiting for each other."""
    stop_on_sigterm()
    client = RipeRisClient(hosts)
    producer = create_producer()
    stats = DeliveryStats()
    name = ", ".join(host.partition(".")[0] for host in hosts)
    failures = 0
    reported_at = time.monotonic()
    reported = 0

    while True:
        try:
            client.connect()

            # After every connect, the first included: this process may be the
            # quick replacement of one that died.
            produce_bgp_event(producer, gap_message(hosts, time.time()), on_delivery=stats.on_delivery)
            print(f"Listening to {name}")

            for event in client.messages():
                # A message arrived, so the connection is healthy again.
                failures = 0
                produce_bgp_event(producer, event, on_delivery=stats.on_delivery)
                now = time.monotonic()

                if now - reported_at >= REPORT_SECONDS:
                    print(
                        f"{(stats.delivered - reported) / (now - reported_at):,.0f} msg/s, "
                        f"{stats.failed:,} failed: {name}"
                    )
                    reported, reported_at = stats.delivered, now

        except KeyboardInterrupt:
            break

        except Exception as exc:
            delay = backoff_delay(failures)
            failures += 1
            print(f"Lost {name}: {exc!r}. Reconnecting in {delay:.1f}s")
            time.sleep(delay)

        finally:
            client.close()

    # flush() waits for outstanding messages; it returns how many are still
    # unconfirmed after the timeout.
    print(f"Stopped {name}. {producer.flush(10)} messages unconfirmed.")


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
    stop_on_sigterm()
    groups = split_hosts(wait_for_hosts(), RIPE_CONNECTIONS)
    workers = [multiprocessing.Process(target=listen, args=(group,), daemon=True) for group in groups]

    for worker in workers:
        worker.start()

    try:
        # listen() never returns by itself. If one does die, stop everything
        # and let the supervisor start again, rather than run with some collectors missing.
        while all(worker.is_alive() for worker in workers):
            time.sleep(2)

        sys.exit("A connection's process died.")

    except KeyboardInterrupt:
        for worker in workers:
            worker.terminate()  # SIGTERM: each one flushes what it still holds

        for worker in workers:
            worker.join(timeout=8)


if __name__ == "__main__":
    main()
