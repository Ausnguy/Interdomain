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
        FRIEND: Network(FRIEND, "ACME Networks LLC", "ACME-2", "US"),
    }
    rpki = Rpki.from_csv([f"AS{OWNER},10.0.0.0/24,24,x,0", f"AS{OWNER},10.9.0.0/16,16,x,0"])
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
    assert body["summary"] == "Acme Networks lost 2 of its 20 prefixes."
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
    assert body["summary"] == "Acme Networks lost all 20 prefixes, now restored."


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
    for peer in range(35):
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
    everyone(detector, T0 + 1, announce=["10.0.1.0/24"], origin=FRIEND)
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
    event = detector.by_key[("visibility_loss", OWNER)]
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


# -- found by an outside reviewer, each of these once went wrong ------------


@pytest.fixture
def slow_start():
    """Still listening for its first 15 minutes, with a /16 around the /24s."""
    routes = {prefix: {OWNER: PEERS} for prefix in OWNED} | {"10.20.0.0/22": {OWNER: PEERS}}
    rpki = Rpki.from_csv([f"AS{OWNER},10.0.0.0/24,24,x,0"])
    found = Detector(Reference(routes, {}, rpki, T0), Settings(warmup=900))
    found.process(update(0, T0))
    return found


def test_an_outage_that_began_while_learning_is_reported_afterwards(slow_start):
    everyone(slow_start, T0 + 1, withdraw=OWNED)
    assert quiet(slow_start, 5, 890) == []
    event, change = only(quiet(slow_start, 890, 930))
    assert change == "opened" and event.started == T0 + 1


def test_a_hijack_that_began_while_learning_is_reported_afterwards(slow_start):
    everyone(slow_start, T0 + 1, announce=["10.0.0.0/24"], origin=OTHER)
    assert quiet(slow_start, 5, 890) == []
    event, change = only(quiet(slow_start, 890, 930))
    assert change == "opened" and event.severity == "high"


def test_severity_follows_the_witnesses(detector):
    everyone(detector, T0 + 1, peers=range(12), announce=["10.0.0.0/24"], origin=OTHER)
    event, _ = only(detector.tick())
    assert event.severity == "medium"
    everyone(detector, T0 + 6, announce=["10.0.0.0/24"], origin=OTHER)
    event, change = only(detector.tick())
    assert change == "updated" and event.severity == "high" and event.peers == PEERS


def test_an_origin_change_ends_when_the_route_does(detector):
    everyone(detector, T0 + 1, announce=["10.0.0.0/24"], origin=OTHER)
    first, _ = only(detector.tick())
    everyone(detector, T0 + 10, peers=range(50), announce=["10.0.0.0/24"], origin=OWNER)
    everyone(detector, T0 + 10, peers=range(50, PEERS), withdraw=["10.0.0.0/24"])
    event, change = only(detector.tick())
    assert change == "closed" and event.outcome == "reverted"
    assert "announced 1 prefix" in detector.describe(event)["summary"]

    # The same again soon is the same event, not a second one...
    everyone(detector, T0 + 20, announce=["10.0.0.0/24"], origin=OTHER)
    event, change = only(detector.tick())
    assert event is first and event.ended is None

    # ...and an hour later it is news.
    everyone(detector, T0 + 30, announce=["10.0.0.0/24"], origin=OWNER)
    quiet(detector, 31, 3700)
    everyone(detector, T0 + 3700, announce=["10.0.0.0/24"], origin=OTHER)
    event, change = only(detector.tick())
    assert change == "opened" and event is not first


def test_a_piece_of_a_larger_block_without_rpki(slow_start):
    quiet(slow_start, 5, 930)
    everyone(slow_start, T0 + 931, announce=["10.20.1.0/24"], origin=OTHER)
    event, _ = only(slow_start.tick())
    body = slow_start.describe(event)
    assert body["network"]["asn"] == OWNER and body["rpki"] == "not_found"
    assert body["now"][0]["covered_by"] == "10.20.0.0/22"


def test_a_covered_loss_is_told_as_one():
    routes = {prefix: {OWNER: PEERS} for prefix in OWNED} | {"10.0.0.0/16": {OWNER: PEERS}}
    detector = Detector(Reference(routes, {OWNER: Network(OWNER, "Acme")}), Settings(warmup=0))
    detector.process(update(0, T0))
    everyone(detector, T0 + 1, withdraw=OWNED)
    body = detector.describe(only(quiet(detector, 5, 140))[0])
    assert body["severity"] == "low" and body["prefixes_dark_peak"] == 0
    assert body["summary"] == "Acme withdrew 20 of its 21 prefixes, but broader routes still cover them."


def test_dead_sessions_are_not_a_recovery(detector):
    everyone(detector, T0 + 1, withdraw=OWNED[:1])
    assert only(quiet(detector, 5, 140))[1] == "opened"
    for peer in range(80):
        detector.process({"timestamp": T0 + 141, "type": "STATE", "state": "down", "peer": f"192.0.2.{peer}", "host": f"rrc{peer % 5:02d}.ripe.net"})
    assert not [c for _, c in quiet(detector, 142, 200) if c == "closed"]


def test_recovery_is_seen_after_the_baseline_forgot(detector):
    everyone(detector, T0 + 1, withdraw=OWNED[:1])
    assert only(quiet(detector, 5, 140))[1] == "opened"
    detector.set_reference(Reference({p: {OWNER: PEERS} for p in OWNED[1:]} | {OWNED[0]: {OWNER: 4}}))
    everyone(detector, T0 + 150, announce=OWNED[:1])
    assert only(detector.tick())[1] == "closed"


def test_a_clock_in_the_future_changes_nothing():
    routes = {prefix: {OWNER: PEERS} for prefix in OWNED}
    detector = Detector(Reference(routes), Settings(warmup=0), wall_clock=lambda: T0 + 140)
    detector.process(update(0, T0))
    detector.process(update(1, T0 + 86400))
    assert detector.now == T0
    everyone(detector, T0 + 1, withdraw=OWNED)
    assert only(quiet(detector, 5, 140))[1] == "opened"


def test_a_second_outage_is_a_second_event(detector):
    everyone(detector, T0 + 1, withdraw=OWNED[:3])
    first = only(quiet(detector, 5, 140))[0]
    quiet(detector, 140, 900)
    everyone(detector, T0 + 900, withdraw=OWNED[5:9])
    second, change = only(quiet(detector, 901, 1040))
    assert change == "opened" and second is not first
    everyone(detector, T0 + 1050, announce=OWNED[:3])
    event, change = only(detector.tick())
    assert event is first and change == "closed"


def test_china_and_china_are_not_one_company():
    names = {1: Network(1, "China Mobile Communications"), 2: Network(2, "China Unicom Backbone"), 3: Network(3, "Acme Inc."), 4: Network(4, "ACME LLC")}
    detector = Detector(Reference({}, names))
    assert not detector.same_operator(1, 2)
    assert detector.same_operator(3, 4)


def test_an_invalid_origin_is_never_played_down(detector):
    everyone(detector, T0 + 1, announce=["10.0.0.0/24"], origin=FRIEND)
    assert only(detector.tick())[0].severity == "high"


def test_stray_peers_do_not_make_an_origin_usual():
    detector = Detector(Reference({"10.0.0.0/24": {OWNER: 300, OTHER: 2}}), Settings(warmup=0))
    detector.process(update(0, T0))
    everyone(detector, T0 + 1, announce=["10.0.0.0/24"], origin=OTHER)
    assert only(detector.tick())[1] == "opened"


def test_after_giving_up_one_late_withdrawal_is_not_news(detector):
    everyone(detector, T0 + 1, peers=range(90), withdraw=OWNED[:1])
    assert only(quiet(detector, 5, 140))[1] == "opened"
    assert [c for _, c in quiet(detector, 140, 22_000)] == ["closed"]
    everyone(detector, T0 + 22_001, peers=range(90, 95), withdraw=OWNED[:1])
    assert quiet(detector, 22_005, 22_400) == []


def test_a_lost_connection_is_not_news_about_routes(detector):
    everyone(detector, T0 + 1, withdraw=OWNED[:1])
    assert only(quiet(detector, 5, 140))[1] == "opened"
    # Two of five collectors drop out. The other three still say it is gone.
    detector.process({"type": "INTERDOMAIN_GAP", "timestamp": T0 + 141, "hosts": ["rrc00.ripe.net", "rrc01.ripe.net"]})
    assert not [c for _, c in quiet(detector, 142, 300) if c == "closed"]
    everyone(detector, T0 + 301, announce=OWNED[:1])
    assert only(detector.tick())[1] == "closed"


def fresh(routes, at, networks=None):
    return Reference(routes, networks or {}, Rpki(), at)


def test_a_new_baseline_does_not_turn_old_withdrawals_into_an_outage():
    detector = Detector(fresh({OWNED[0]: {OWNER: PEERS * 2}}, T0), Settings(warmup=0))
    detector.process(update(0, T0))
    everyone(detector, T0 + 1, withdraw=OWNED[:1])  # half of them, for good
    assert quiet(detector, 5, 200) == []
    detector.set_reference(fresh({OWNED[0]: {OWNER: PEERS}}, T0 + 150))
    detector.process(update(150, T0 + 201, withdraw=OWNED[:1]))
    assert quiet(detector, 205, 500) == []
    assert len(detector.withdrawn[OWNED[0]]) == 1


def test_a_new_baseline_frees_what_left_for_good(detector):
    everyone(detector, T0 + 1, withdraw=OWNED[:5])
    quiet(detector, 5, 22_000)  # long enough to give up on them
    detector.set_reference(fresh({p: {OWNER: PEERS} for p in OWNED[5:]}, T0 + 21_000))
    assert not detector.withdrawn and not detector.losses


def test_an_origin_the_new_baseline_accepts_is_settled_not_reverted(detector):
    everyone(detector, T0 + 1, announce=["10.0.1.0/24"], origin=OTHER)
    assert only(detector.tick())[1] == "opened"
    detector.set_reference(fresh({"10.0.1.0/24": {OTHER: PEERS}}, T0 + 5))
    everyone(detector, T0 + 6, announce=["10.0.1.0/24"], origin=OTHER)
    event, change = only(detector.tick())
    assert change == "closed" and event.outcome == "settled"


def test_a_settled_origin_stays_settled_with_an_old_baseline(detector):
    everyone(detector, T0 + 1, announce=["10.0.1.0/24"], origin=OTHER)
    assert [c for _, c in detector.tick() + quiet(detector, 5, 22_000)] == ["opened", "closed"]
    detector.set_reference(fresh({"10.0.1.0/24": {OWNER: PEERS}}, T0))
    everyone(detector, T0 + 22_001, announce=["10.0.1.0/24"], origin=OTHER)
    assert detector.tick() == []


def test_our_own_gap_message_does_not_move_the_clock(detector):
    everyone(detector, T0 + 1, withdraw=OWNED[:1])
    assert only(quiet(detector, 5, 140))[1] == "opened"
    # The feed runs a minute late, our clock does not.
    detector.process({"type": "INTERDOMAIN_GAP", "timestamp": T0 + 200, "hosts": ["rrc09.ripe.net"]})
    assert detector.now < T0 + 140 and quiet(detector, 141, 200) == []


def test_a_loss_can_close_with_few_voters_left():
    detector = Detector(fresh({OWNED[0]: {OWNER: 60}}, T0), Settings(warmup=0))
    detector.process(update(0, T0))
    everyone(detector, T0 + 1, peers=range(60), withdraw=OWNED[:1])
    assert only(quiet(detector, 5, 140))[1] == "opened"
    detector.process({"type": "INTERDOMAIN_GAP", "timestamp": T0 + 141, "hosts": ["rrc00.ripe.net"]})
    everyone(detector, T0 + 145, peers=[p for p in range(60) if p % 5], announce=OWNED[:1])
    assert only(detector.tick())[1] == "closed"


def test_the_owner_is_known_while_its_block_is_down(slow_start):
    quiet(slow_start, 5, 930)
    everyone(slow_start, T0 + 931, withdraw=["10.20.0.0/22"])
    slow_start.tick()
    everyone(slow_start, T0 + 935, announce=["10.20.1.0/24"], origin=OTHER)
    assert [e.kind for e, _ in slow_start.tick()] == ["origin_change"]


def test_nothing_is_left_behind(detector):
    everyone(detector, T0 + 1, announce=["10.0.1.0/24"], origin=OTHER)
    everyone(detector, T0 + 1, withdraw=OWNED[2:4])
    quiet(detector, 5, 140)
    everyone(detector, T0 + 145, announce=OWNED[1:4])
    detector.tick()
    assert not (detector.open or detector.withdrawn or detector.losses or detector.loss_event or detector.foreign or detector.sample_path)


def test_a_planned_move_is_cleared_once_rpki_catches_up(detector):
    everyone(detector, T0 + 1, announce=["10.0.0.0/24"], origin=OTHER)
    event, _ = only(detector.tick())
    assert event.severity == "high" and detector.wants_rpki
    detector.set_rpki(Rpki.from_csv([f"AS{OTHER},10.0.0.0/24,24,x,0"]))
    event, change = only(quiet(detector, 5, 10))
    body = detector.describe(event)
    assert change == "updated" and body["rpki"] == "valid" and body["severity"] == "low"
    assert body["timeline"][-1]["text"] == "RPKI status changed to valid."
    assert not detector.wants_rpki and quiet(detector, 10, 60) == []


def test_a_new_baseline_keeps_the_rpki_data(detector):
    detector.set_reference(Reference({p: {OWNER: PEERS} for p in OWNED}, {}))
    assert detector.reference.rpki.roas


@pytest.mark.parametrize("prefix, told", [("10.0.0.0/24", True), ("10.0.1.0/24", False)])
def test_what_few_see_only_matters_when_forbidden(prefix, told):
    rpki = Rpki.from_csv([f"AS{OWNER},10.0.0.0/24,24,x,0"])
    detector = Detector(Reference({p: {OWNER: 400} for p in OWNED}, {}, rpki, T0), Settings(warmup=0))
    detector.process(update(0, T0))
    everyone(detector, T0 + 1, peers=range(15), announce=[prefix], origin=OTHER)
    assert bool(detector.tick()) is told
