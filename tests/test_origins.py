from datetime import datetime, timedelta, timezone

from interdomain.processing.origins import (
    ACTIVE_WITHIN,
    ESTABLISHED_AFTER,
    canonical_prefix,
    detect_origin_alerts,
    observe_origins,
    origin_asn,
)

T0 = datetime(2026, 10, 30, 12, 0, tzinfo=timezone.utc)


def row(path, observed_at=T0, prefix="203.0.113.0/24", event_type="announcement",
        collector="rrc00.ripe.net", peer_asn="64500"):
    return {
        "observed_at": observed_at,
        "prefix": prefix,
        "event_type": event_type,
        "collector": collector,
        "peer_asn": peer_asn,
        "path": path,
    }


def known_for(prefix="203.0.113.0/24", **origins):
    """known_for(AS64496=(first, last)) -> KnownOrigins for one prefix."""
    return {prefix: {int(name[2:]): span for name, span in origins.items()}}


# --- origin extraction ------------------------------------------------------


def test_origin_is_the_last_hop():
    assert origin_asn([64500, 64501, 64496]) == 64496


def test_prepending_does_not_change_the_origin():
    assert origin_asn([64500, 64496, 64496, 64496]) == 64496


def test_trailing_as_set_has_no_single_origin():
    # An aggregate: any member could be "the" origin, so don't guess.
    assert origin_asn([64500, [64496, 64497]]) is None


def test_missing_or_empty_path_has_no_origin():
    assert origin_asn(None) is None
    assert origin_asn([]) is None


def test_as_set_in_the_middle_does_not_hide_the_origin():
    assert origin_asn([64500, [64501, 64502], 64496]) == 64496


def test_canonical_prefix_matches_postgres_spelling():
    assert canonical_prefix("2001:0db8:0:0::/32") == "2001:db8::/32"
    assert canonical_prefix("not-a-prefix") is None


# --- observing a batch ------------------------------------------------------


def test_observations_group_by_prefix_and_origin():
    later = T0 + timedelta(seconds=30)
    rows = [
        row([64500, 64496], T0),
        row([64501, 64496], later, collector="rrc11.ripe.net"),
        row([64500, 64497], T0),
    ]

    observed = observe_origins(rows)

    assert [(o.origin_asn, o.first_seen, o.last_seen) for o in observed] == [
        (64496, T0, later),
        (64497, T0, T0),
    ]
    # Context comes from the first sighting.
    assert observed[0].collector == "rrc00.ripe.net"
    assert observed[0].path == [64500, 64496]


def test_withdrawals_and_unusable_paths_are_ignored():
    rows = [
        row(None, event_type="withdrawal"),
        row([64500, [64496, 64497]]),
        row([64500, 64496], prefix="garbage"),
    ]

    assert observe_origins(rows) == []


def test_out_of_order_rows_still_find_the_earliest_time():
    early = T0 - timedelta(seconds=10)
    observed = observe_origins([row([64500, 64496], T0), row([64500, 64496], early)])

    assert observed[0].first_seen == early
    assert observed[0].last_seen == T0


# --- detection --------------------------------------------------------------


def long_ago():
    return T0 - ESTABLISHED_AFTER - timedelta(hours=2)


def test_new_origin_while_old_one_is_active_is_moas():
    known = known_for(AS64496=(long_ago(), T0 - timedelta(minutes=1)))
    observed = observe_origins([row([64500, 64666])])

    alerts = detect_origin_alerts(observed, known)

    assert len(alerts) == 1
    assert alerts[0].kind == "moas"
    assert alerts[0].new_origin == 64666
    assert alerts[0].known_origins == [64496]
    assert alerts[0].path == [64500, 64666]


def test_new_origin_after_old_one_went_quiet_is_an_origin_change():
    quiet_since = T0 - ACTIVE_WITHIN - timedelta(minutes=5)
    known = known_for(AS64496=(long_ago(), quiet_since))

    alerts = detect_origin_alerts(observe_origins([row([64500, 64666])]), known)

    assert [a.kind for a in alerts] == ["origin_change"]


def test_known_origin_does_not_alert():
    known = known_for(AS64496=(long_ago(), T0))

    assert detect_origin_alerts(observe_origins([row([64500, 64496])]), known) == []


def test_unknown_prefix_does_not_alert():
    assert detect_origin_alerts(observe_origins([row([64500, 64666])]), {}) == []


def test_baseline_must_be_established():
    # The old origin was first seen five minutes ago: not a baseline yet.
    recent = T0 - timedelta(minutes=5)
    known = known_for(AS64496=(recent, T0))

    assert detect_origin_alerts(observe_origins([row([64500, 64666])]), known) == []


def test_origins_not_seen_for_a_day_are_not_a_baseline():
    stale = T0 - timedelta(days=3)
    known = known_for(AS64496=(stale - timedelta(days=2), stale))

    assert detect_origin_alerts(observe_origins([row([64500, 64666])]), known) == []


def test_known_origins_lists_only_the_established_ones():
    known = known_for(
        AS64496=(long_ago(), T0),
        AS64497=(T0 - timedelta(minutes=2), T0),  # too new to be a baseline
    )

    alerts = detect_origin_alerts(observe_origins([row([64500, 64666])]), known)

    assert alerts[0].known_origins == [64496]


def test_each_prefix_is_checked_independently():
    known = known_for(AS64496=(long_ago(), T0))
    rows = [
        row([64500, 64666]),
        row([64500, 64666], prefix="198.51.100.0/24"),
    ]

    alerts = detect_origin_alerts(observe_origins(rows), known)

    assert [a.prefix for a in alerts] == ["203.0.113.0/24"]
