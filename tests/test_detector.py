import pytest

from interdomain.processing.detector import Detector, Settings, collapse
from interdomain.processing.reference import Network, Reference, Rpki

T0 = 1_800_000_000.0
PEERS = 100
OWNER, OTHER, FRIEND = 100, 200, 300
OWNED = [f"10.0.{n}.0/24" for n in range(20)]


@pytest.fixture
def detector():
    routes = {prefix: {OWNER: PEERS} for prefix in OWNED}
    routes["84.205.65.0/24"] = {12654: PEERS}
    names = {
        OWNER: Network(OWNER, "Acme Networks", "ACME", "US"),
        OTHER: Network(OTHER, "Rival Hosting", "RIVAL", "DE"),
        FRIEND: Network(FRIEND, "Acme Cloud", "ACME-2", "US"),
    }
    rpki = Rpki.from_roas([{"asn": OWNER, "prefix": "10.0.0.0/24", "maxLength": 24}, {"asn": OWNER, "prefix": "10.9.0.0/16", "maxLength": 16}])
    found = Detector(Reference(routes, names, rpki, T0), Settings(warmup=0))
    found.process(update(0, T0))
    return found


def update(peer, at, announce=(), withdraw=(), origin=OWNER, host=None, **extra):
    return {
        "timestamp": at,
        "type": "UPDATE",
        "peer": f"192.0.2.{peer}",
        "peer_asn": str(1000 + peer),
        "host": host or f"rrc{peer % 5:02d}.ripe.net",
        "path": [1000 + peer, origin],
        "announcements": [{"next_hop": "192.0.2.1", "prefixes": list(announce)}] if announce else [],
        "withdrawals": list(withdraw),
        **extra,
    }


def everyone(detector, at, peers=range(PEERS), **what):
    for peer in peers:
        detector.process(update(peer, at, **what))


def only(changes):
    assert len(changes) == 1, changes
    return changes[0]


def test_a_loss_needs_most_peers_and_time(detector):
    everyone(detector, T0 + 1, peers=range(80), withdraw=OWNED[:2])
    assert detector.tick() == []  # too soon: could be path hunting

    event, change = only(quiet(detector, 5, 135))
    body = detector.describe(event)
    assert change == "opened"
    assert body["kind"] == "visibility_loss"
    assert body["prefixes_gone"] == 2 and body["peers"] == 80 and body["peers_usual"] == PEERS
    assert body["summary"] == "Acme Networks lost 2 of 20 prefixes."
    assert detector.tick() == []  # nothing new, nothing said


def test_a_minority_of_peers_is_not_a_loss(detector):
    everyone(detector, T0 + 1, peers=range(50), withdraw=OWNED)
    detector.process(update(0, T0 + 500))
    assert detector.tick() == []


def test_a_short_blip_is_not_a_loss(detector):
    everyone(detector, T0 + 1, withdraw=OWNED[:1])
    detector.tick()
    everyone(detector, T0 + 19, announce=OWNED[:1])
    detector.tick()
    for step in range(20):
        detector.process(update(0, T0 + 20 + step * 15))
        assert detector.tick() == []


def test_a_loss_closes_when_the_routes_return(detector):
    everyone(detector, T0 + 1, withdraw=OWNED)
    event, _ = only(quiet(detector, 5, 140))
    assert event.severity == "high"

    everyone(detector, T0 + 140, announce=OWNED[:15])
    event, change = only(detector.tick())
    assert change == "updated" and len(event.open_prefixes) == 5

    everyone(detector, T0 + 150, announce=OWNED[15:])
    event, change = only(detector.tick())
    body = detector.describe(event)
    assert change == "closed" and body["outcome"] == "restored" and body["status"] == "closed"
    assert body["summary"] == "Acme Networks lost all 20 prefixes, and got them back."


def quiet(detector, start, end):
    """Keep the feed alive without anything happening."""
    changes = []
    for at in range(start, end, 15):
        detector.process(update(0, T0 + at))
        changes += detector.tick()
    return changes


def test_a_peer_going_down_takes_its_vote_with_it(detector):
    everyone(detector, T0 + 1, peers=range(65), withdraw=OWNED[:1])
    detector.tick()
    for peer in range(10):
        detector.process({"timestamp": T0 + 5, "type": "STATE", "state": "down", "peer": f"192.0.2.{peer}", "host": f"rrc{peer % 5:02d}.ripe.net"})
    assert quiet(detector, 10, 300) == []


def test_a_hole_in_our_feed_never_looks_like_an_outage(detector):
    everyone(detector, T0 + 1, withdraw=OWNED[:1])
    detector.tick()
    detector.process(update(0, T0 + 600))
    assert detector.tick() == []


def test_an_open_loss_is_marked_unknown_after_a_hole(detector):
    everyone(detector, T0 + 1, withdraw=OWNED[:1])
    assert only(quiet(detector, 5, 140))[1] == "opened"
    detector.process(update(0, T0 + 600))
    event, change = only(detector.tick())
    assert change == "closed" and event.outcome == "interrupted"


def test_beacons_are_ignored(detector):
    everyone(detector, T0 + 1, withdraw=["84.205.65.0/24"])
    assert quiet(detector, 5, 300) == []


def test_new_origin_against_rpki(detector):
    everyone(detector, T0 + 1, peers=range(60), announce=["10.0.0.0/24"], origin=OTHER)
    event, change = only(detector.tick())
    body = detector.describe(event)
    assert change == "opened" and body["severity"] == "high" and body["rpki"] == "invalid_origin"
    assert body["network"]["asn"] == OWNER and body["new_origin"]["asn"] == OTHER
    assert "hijack" not in str(body).lower()


@pytest.mark.parametrize("peers, host", [(range(5), None), (range(60), "rrc00.ripe.net")])
def test_new_origin_needs_independent_witnesses(detector, peers, host):
    everyone(detector, T0 + 1, peers=peers, announce=["10.0.0.0/24"], origin=OTHER, host=host)
    assert detector.tick() == []


def test_private_origins_are_ignored(detector):
    everyone(detector, T0 + 1, announce=["10.0.0.0/24"], origin=64512)
    assert detector.tick() == []


def test_a_sibling_is_probably_housekeeping(detector):
    everyone(detector, T0 + 1, announce=["10.0.0.0/24"], origin=FRIEND)
    body = detector.describe(only(detector.tick())[0])
    assert body["same_operator_hint"] is True and body["severity"] == "low"


def test_a_more_specific_of_someone_elses_space(detector):
    everyone(detector, T0 + 1, announce=["10.9.1.0/24"], origin=OTHER)
    body = detector.describe(only(detector.tick())[0])
    assert body["network"]["asn"] == OWNER and body["rpki"] == "invalid_origin"


def test_unused_space_coming_into_use_is_not_news(detector):
    everyone(detector, T0 + 1, announce=["172.99.0.0/16"], origin=OTHER)
    assert detector.tick() == []


def test_many_prefixes_from_one_newcomer_are_one_event(detector):
    everyone(detector, T0 + 1, announce=OWNED, origin=OTHER)
    event, _ = only(detector.tick())
    assert len(event.prefixes) == 20


def test_flapping_counts_withdrawals_per_peer(detector):
    changes = []
    for at in range(10, 700, 10):
        what = {"withdraw": OWNED[:1]} if at % 20 else {"announce": OWNED[:1]}
        everyone(detector, T0 + at, peers=range(30), **what)
        changes += detector.tick()
    event, change = changes[0]
    assert change == "opened" and event.kind == "flapping"


def test_nothing_is_published_while_learning():
    routes = {prefix: {OWNER: PEERS} for prefix in OWNED}
    detector = Detector(Reference(routes), Settings(warmup=900))
    detector.process(update(0, T0))
    everyone(detector, T0 + 1, withdraw=OWNED)
    everyone(detector, T0 + 1, announce=["10.0.0.0/24"], origin=OTHER)
    assert quiet(detector, 5, 800) == []


def test_new_reference_keeps_what_is_broken_now(detector):
    everyone(detector, T0 + 1, withdraw=OWNED[:1])
    assert only(quiet(detector, 5, 140))[1] == "opened"
    detector.set_reference(Reference({p: {OWNER: PEERS} for p in OWNED[1:]}, detector.reference.networks))
    everyone(detector, T0 + 150, announce=OWNED[:1])
    assert only(detector.tick())[1] == "closed"


def test_the_timeline_is_bounded(detector):
    everyone(detector, T0 + 1, withdraw=OWNED)
    quiet(detector, 5, 140)
    for round_ in range(60):
        at = T0 + 135 + round_ * 10
        everyone(detector, at, announce=OWNED[:1])
        detector.tick()
        everyone(detector, at + 5, withdraw=OWNED[:1])
    event = detector.open[("visibility_loss", OWNER)]
    assert len(event.timeline) <= detector.settings.max_timeline
    assert event.timeline[1]["text"].startswith("20 prefixes lost")


def test_garbage_does_not_raise(detector):
    detector.process({})
    detector.process({"timestamp": T0 + 1, "type": "UPDATE", "path": [[1, 2]], "announcements": [{"prefixes": ["10.0.0.0/24"]}]})


def test_collapse():
    assert collapse([1, 2, 2, 2, 3, 2]) == [1, 2, 3, 2]


def test_spread_is_the_real_order(detector):
    for peer in range(80):
        detector.process(update(peer, T0 + 1 + peer / 10, withdraw=OWNED[:1]))
    event, _ = only(quiet(detector, 10, 140))
    spread = event.spread
    times = sorted(t for found in spread["collectors"].values() for t in found)
    assert spread["prefix"] == OWNED[0] and len(times) == 80
    assert times[0] == 0 and times[-1] == pytest.approx(7.9)
    assert set(spread["collectors"]) == {f"rrc{n:02d}" for n in range(5)}
