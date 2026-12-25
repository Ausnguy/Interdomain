"""Record the live feed, and run the detector over the recording.

  python scripts/replay.py record 30 feed.jsonl.gz     # minutes
  python scripts/replay.py run feed.jsonl.gz           # about 20x real time

For tuning: change a threshold, run it again, compare what it says.
"""

import gzip
import json
from pathlib import Path
import sys
import time

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from interdomain.config import REFERENCE_DIR
from interdomain.ingestion.ripe_client import RipeRisClient
from interdomain.processing.detector import Detector, Settings, run
from interdomain.processing.reference import download_stale, fetch_rpki, load_reference


def record(minutes: float, target: str) -> None:
    client = RipeRisClient()
    client.connect()
    until = time.monotonic() + minutes * 60

    with gzip.open(target, "wt", compresslevel=3) as out:
        for message in client.messages():
            message.pop("community", None)
            out.write(json.dumps(message, separators=(",", ":")) + "\n")

            if time.monotonic() > until:
                break

    client.close()


def replay(source: str) -> None:
    download_stale(REFERENCE_DIR)
    # Short, because recordings are. Everything from before still counts.
    reference = load_reference(REFERENCE_DIR)
    reference.rpki = fetch_rpki(REFERENCE_DIR)
    detector = Detector(reference, Settings(warmup=300))
    events = {}

    with gzip.open(source, "rt") as lines:
        for event, change in run(detector, map(json.loads, lines)):
            events[event.id] = event
            print(f"{change:8}{event.severity:8}{detector.describe(event)['summary']}")

    print(f"{len(events)} events in {(detector.now - (detector.started or 0)) / 60:.0f} minutes")


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "record":
        record(float(sys.argv[2]), sys.argv[3])
    elif len(sys.argv) == 3 and sys.argv[1] == "run":
        replay(sys.argv[2])
    else:
        sys.exit(__doc__)
