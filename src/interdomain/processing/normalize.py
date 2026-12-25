from datetime import datetime, timedelta, timezone
from typing import Any

from interdomain.processing.regions import get_region


MAX_FUTURE = timedelta(minutes=2)


def normalize_next_hop(value: Any) -> str | None:
    if value is None:
        return None

    if isinstance(value, list):
        return value[0] if value else None

    if isinstance(value, str):
        return value.split(",")[0].strip()

    return str(value)


def normalize_bgp_event(event: dict[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []

    timestamp = event.get("timestamp")
    observed_at = (
        datetime.fromtimestamp(timestamp, tz=timezone.utc)
        if timestamp is not None
        else datetime.now(timezone.utc)
    )

    # A peer with a clock in the future would pin "latest" to its bad time.
    now = datetime.now(timezone.utc)

    if observed_at > now + MAX_FUTURE:
        observed_at = now

    collector = event.get("host")

    common = {
        "observed_at": observed_at,
        "peer": event.get("peer"),
        "peer_asn": event.get("peer_asn"),
        "path": event.get("path"),
        "collector": collector,
        "collector_region": get_region(collector),
    }

    for announcement in event.get("announcements", []) or []:
        for prefix in announcement.get("prefixes", []) or []:
            rows.append(
                {
                    **common,
                    "event_type": "announcement",
                    "prefix": prefix,
                    "next_hop": normalize_next_hop(
                        announcement.get("next_hop")
                    ),
                }
            )

    for prefix in event.get("withdrawals", []) or []:
        rows.append(
            {
                **common,
                "event_type": "withdrawal",
                "prefix": prefix,
                "next_hop": None,
            }
        )

    return rows