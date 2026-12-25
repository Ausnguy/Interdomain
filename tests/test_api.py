"""The public API against a real Postgres, logged in as the restricted role."""

import json
import os
import secrets
import time
from datetime import datetime, timezone
from pathlib import Path

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from starlette.websockets import WebSocketDisconnect

from interdomain.api.settings import ApiSettings
from interdomain.processing.detector import Detector, Settings
from interdomain.processing.reference import Network, Reference
from interdomain.storage.events import interrupt_open_events, publish_pulse, store_changes, store_reference
from interdomain.storage.migrate import run_migrations
from interdomain.storage.roles import API_ROLE, ensure_api_role

URL = os.getenv("TEST_DATABASE_URL")
pytestmark = [pytest.mark.database, pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL is not set")]
ROOT = Path(__file__).resolve().parents[1]
SITE = "https://site.test"


@pytest.fixture(scope="module")
def database():
    """A throwaway database. The role is shared by the server, so its password
    is only touched when nothing else on that server uses it."""
    name = f"interdomain_test_{secrets.token_hex(4)}"
    server = psycopg.connect(URL, autocommit=True)
    if server.execute("SELECT 1 FROM pg_database WHERE datname = 'interdomain'").fetchone() and not os.getenv("TEST_DATABASE_DISPOSABLE"):
        pytest.fail("This server holds a real interdomain database. Point TEST_DATABASE_URL at a disposable one.")
    server.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    owner = make_conninfo(URL, dbname=name)

    try:
        with psycopg.connect(owner, autocommit=True) as conn:
            assert run_migrations(conn, ROOT / "sql/schema.sql", ROOT / "sql/migrations")[-1] == "005_events_feed"
            assert run_migrations(conn, ROOT / "sql/schema.sql", ROOT / "sql/migrations") == []
            password = secrets.token_urlsafe(12)
            ensure_api_role(conn, password)
            ensure_api_role(conn, password)
            store_reference(
                conn,
                Reference(
                    {"192.0.2.0/24": {100: 300}, "192.0.0.0/16": {200: 310}, "2001:db8::/32": {100: 290}},
                    {100: Network(100, "Acme Networks", "ACME", "US"), 200: Network(200, "100% Rival_Hosting", "RIVAL", "DE")},
                ),
                {100: 2, 200: 1},
            )
        parts = conninfo_to_dict(owner)
        yield owner, make_conninfo(**{**parts, "user": API_ROLE, "password": password})
    finally:
        server.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name)))
        server.close()


@pytest.fixture
def owner(database):
    with psycopg.connect(database[0], autocommit=True) as conn:
        yield conn


def make_app(database, monkeypatch, **overrides):
    from interdomain.api import main

    monkeypatch.setattr(main, "api_dsn", lambda: database[1])
    return main.create_app(ApiSettings(site_origins=frozenset({SITE}), **overrides))


@pytest.fixture
def client(database, monkeypatch):
    with TestClient(make_app(database, monkeypatch, burst=1000, anonymous_per_minute=6000, anonymous_streams=3, replay_page=2), client=("198.51.100.7", 1)) as found:
        wait_for(lambda: found.app.state.hub.healthy)
        yield found


def wait_for(condition, seconds=5):
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.02)


def body(**changes):
    now = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    return {
        "id": f"ev_{secrets.token_hex(6)}",
        "kind": "visibility_loss",
        "severity": "low",
        "status": "open",
        "outcome": None,
        "started_at": now,
        "updated_at": now,
        "ended_at": None,
        "duration_seconds": 0,
        "network": {"asn": 100, "name": "Acme Networks", "country": "US"},
        "prefixes": ["192.0.2.0/24"],
        "prefix_count": 1,
        "timeline": [],
        "summary": "Acme Networks lost 1 of 2 prefixes.",
        **changes,
    }


def store(owner, *events, change="opened"):
    return store_changes(owner, [(event, event["prefixes"], change, None) for event in events])


# -- reading ---------------------------------------------------------------


def test_status_is_honest_without_a_detector(client):
    answer = client.get("/v1/status").json()
    assert answer["state"] == "offline" and answer["feed_age_seconds"] is None
    assert answer["recording_since"] is None and answer["last_hour"]["minutes_heard"] == 0


def test_missing_minutes_are_null_not_zero(client):
    minutes = client.get("/v1/activity?minutes=10").json()["minutes"]
    assert len(minutes) == 10 and all(m["announcements"] is None for m in minutes)


def test_events_filter_and_paginate(client, owner):
    events = [body(severity=s, network={"asn": 7, "name": "Seven", "country": "FR"}) for s in ("low", "medium", "high")]
    store(owner, *events)
    first = client.get("/v1/events?asn=7&limit=2").json()
    rest = client.get(f"/v1/events?asn=7&limit=2&cursor={first['next_cursor']}").json()
    assert {e["id"] for e in first["events"] + rest["events"]} == {e["id"] for e in events}
    assert rest["next_cursor"] is None
    assert [e["severity"] for e in client.get("/v1/events?asn=7&min_severity=high").json()["events"]] == ["high"]
    assert len(client.get("/v1/events?country=fr").json()["events"]) == 3
    assert client.get("/v1/events?prefix=192.0.2.128/25&asn=7").json()["events"]
    assert not client.get("/v1/events?prefix=203.0.113.0/24").json()["events"]


def test_events_by_time_and_impact(client, owner):
    who = {"network": {"asn": 8, "name": "Eight", "country": "SE"}, "prefixes_usual": 10}
    small = body(**who, started_at="2026-01-01T10:00:30Z", prefixes_dark_peak=1)
    large = body(**who, started_at="2026-01-01T09:59:59Z", prefixes_dark_peak=9, prefix_count=9)
    store(owner, small, large)

    def ids(query):
        return [e["id"] for e in client.get(f"/v1/events?asn=8{query}").json()["events"]]

    assert ids("") == [small["id"], large["id"]]
    assert ids("&order=impact") == [large["id"], small["id"]]
    assert ids("&since=2026-01-01T10:00:00Z&until=2026-01-01T10:01:00Z") == [small["id"]]
    assert client.get("/v1/events?since=yesterday").status_code == 422


def test_one_event(client, owner):
    event = body()
    store(owner, event)
    assert client.get(f"/v1/events/{event['id']}").json() == {**event, "spread": None}
    assert client.get("/v1/events/ev_000000000000").status_code == 404
    assert client.get("/v1/events/nonsense").status_code == 404


def test_link_previews(client, owner):
    event = body(summary='<script>alert("x")</script> & Sons lost 1 of 2 prefixes.', peers=3)
    store_changes(owner, [(event, event["prefixes"], "opened", {"prefix": "192.0.2.0/24", "started_at": event["started_at"], "collectors": {"rrc00": [0, 1], "rrc23": [2], "rrc99": [3]}})])
    picture = client.get(f"/v1/events/{event['id']}/card.png")
    assert picture.headers["content-type"] == "image/png" and picture.content[:8] == b"\x89PNG\r\n\x1a\n"
    page = client.get(f"/preview/event/{event['id']}").text
    assert "<script>" not in page and "&lt;script&gt;" in page and f"/v1/events/{event['id']}/card.png" in page
    assert client.get("/v1/events/ev_000000000000/card.png").status_code == 404


def test_networks_prefixes_and_search(client):
    network = client.get("/v1/networks/100").json()
    assert network["name"] == "Acme Networks" and len(network["prefixes"]) == 2
    routes = client.get("/v1/prefixes/192.0.2.55").json()["routes"]
    assert [r["prefix"] for r in routes] == ["192.0.2.0/24", "192.0.0.0/16"]

    def names(q):
        return [hit["network"]["name"] for hit in client.get("/v1/search", params={"q": q}).json()]

    assert names("acme") == ["Acme Networks"]
    assert names("AS200") == names("rival_h") == ["100% Rival_Hosting"]
    assert names("²") == names("fe80::%x") == names("%") == names("_x") == names("zz") == []
    assert names("192.0.2.1") == ["Acme Networks", "100% Rival_Hosting"]


@pytest.mark.parametrize(
    "path",
    [
        "/v1/events?limit=100000",
        "/v1/events?kind=hijack",
        "/v1/events?prefix=1.2.3.4/99",
        "/v1/events?cursor=%00%00",
        "/v1/events?cursor=bm9wZQ",
        "/v1/events?asn=-1",
        "/v1/prefixes/';DROP TABLE events",
        "/v1/activity?minutes=9999",
        "/v1/search?q=" + "a" * 100,
        "/v1/sse?kind=nope",
        "/v1/tail?asn=x",
        "/v1/sse?after=abc",
        "/v1/search?q=a%00b",
        "/v1/events?prefix=fe80::%251",
        "/v1/prefixes/fe80::%251/128",
        "/v1/sse?prefix=fe80::%251",
        "/v1/events?cursor=MjAyNi0wMS0wMVQwMDowMDowMFp8ZXZfAA",
    ],
)
def test_bad_input_is_refused_not_crashed_on(client, path):
    answer = client.get(path)
    assert answer.status_code == 422
    assert "Traceback" not in answer.text and "psycopg" not in answer.text


def test_security_headers_and_cors(client):
    answer = client.get("/v1/status", headers={"Origin": "https://elsewhere.test"})
    assert answer.headers["access-control-allow-origin"] == "*"
    assert "access-control-allow-credentials" not in answer.headers
    assert answer.headers["x-content-type-options"] == "nosniff"
    assert "default-src 'none'" in answer.headers["content-security-policy"]


# -- the database role -----------------------------------------------------


@pytest.mark.parametrize(
    "statement",
    [
        "DELETE FROM events",
        "UPDATE events SET severity = 3",
        "INSERT INTO event_log (event_id, change, body) VALUES ('x', 'opened', '{}')",
        "SELECT * FROM bgp_events LIMIT 1",
        "UPDATE api_keys SET secret_hash = ''",
        "DELETE FROM api_keys",
        "CREATE TABLE mine (x int)",
        "DROP TABLE routes",
    ],
)
def test_the_api_role_can_do_no_harm(database, statement):
    with psycopg.connect(database[1]) as conn, pytest.raises(psycopg.errors.InsufficientPrivilege):
        conn.execute(statement)


def test_the_role_survives_a_reference_refresh(database, owner, client):
    store_reference(owner, Reference({"192.0.2.0/24": {100: 300}, "192.0.0.0/16": {200: 310}, "2001:db8::/32": {100: 1}}, {100: Network(100, "Acme Networks", "ACME", "US"), 200: Network(200, "100% Rival_Hosting", "RIVAL", "DE")}), {100: 2, 200: 1})
    assert client.get("/v1/prefixes/192.0.2.99").status_code == 200


def test_slow_queries_are_cut_off(client):
    with client.app.state.pool.connection() as conn, pytest.raises(psycopg.errors.QueryCanceled):
        conn.execute("SELECT pg_sleep(10)")


# -- limits and keys -------------------------------------------------------


def test_rate_limit_answers_429_and_ignores_forged_addresses(database, monkeypatch):
    with TestClient(make_app(database, monkeypatch, burst=3, anonymous_per_minute=1), client=("198.51.100.8", 1)) as client:
        codes = [
            client.get("/v1/me/network", headers={"X-Forwarded-For": f"203.0.113.{n}", "CF-Connecting-IP": f"203.0.113.{n}"}).status_code
            for n in range(5)
        ]
        assert codes == [200, 200, 200, 429, 429]
        assert int(client.get("/v1/me/network").headers["retry-after"]) > 0


def test_key_life(client, owner):
    made = client.post("/v1/keys", json={"label": "Office bot"}, headers={"Origin": SITE})
    assert made.status_code == 201 and made.headers["cache-control"] == "no-store"
    token = made.json()["key"]
    secret = token.split("_", 2)[2]
    assert secret not in str(owner.execute("SELECT id, encode(secret_hash, 'escape'), label FROM api_keys").fetchall())

    auth = {"Authorization": f"Bearer {token}"}
    assert client.get("/v1/keys/current", headers=auth).json()["label"] == "Office bot"
    assert client.get("/v1/keys/current").status_code == 401
    assert client.get("/v1/status", headers={"Authorization": f"Bearer {token[:-1]}x"}).status_code == 401

    with client.websocket_connect("/v1/stream", headers=auth) as socket:
        assert socket.receive_json()["key"] == made.json()["id"]
        assert client.delete("/v1/keys/current", headers=auth).status_code == 204
        with pytest.raises(WebSocketDisconnect) as closed:
            while True:
                socket.receive_json()
        assert closed.value.code == 4401

    assert client.get("/v1/status", headers=auth).status_code == 401


def test_the_tail_is_for_people():
    from interdomain.api.main import tail_line

    event = body(updated_at="2026-01-01T10:41:59Z", kind="origin_change", summary="A is announcing B.")
    assert tail_line({"type": "event", "change": "opened", "event": event}, "") == "10:41 * A is announcing B.\n"
    assert tail_line({"type": "event", "change": "updated", "event": event}, "") is None
    assert tail_line({"type": "event", "change": "closed", "event": {**event, "outcome": "interrupted"}}, "") is None
    assert tail_line({"type": "pulse"}, "") is None


def test_other_sites_cannot_mint_keys_and_nobody_gets_many(client):
    assert client.post("/v1/keys", json={"label": "x"}, headers={"Origin": "https://evil.test"}).status_code == 403
    assert client.post("/v1/keys", json={"label": "\x00"}).status_code == 422
    codes = [client.post("/v1/keys", json={"label": "x"}).status_code for _ in range(5)]
    assert codes[-1] == 429


# -- the stream ------------------------------------------------------------


def events_from(socket, count):
    found = []
    while len(found) < count:
        message = socket.receive_json()
        if message["type"] == "event":
            found.append(message)
    return found


def test_live_events_arrive_filtered(client, owner):
    with client.websocket_connect("/v1/stream?asn=555") as socket:
        assert socket.receive_json()["type"] == "hello"
        wait_for(lambda: client.app.state.hub.clients)
        wanted = body(network={"asn": 555, "name": "Mine", "country": "US"})
        store(owner, body(), wanted)
        assert events_from(socket, 1)[0]["event"] == wanted


def test_a_prefix_filter_sees_prefixes_the_body_leaves_out(client, owner):
    event = body(prefixes=["198.51.100.0/24"], prefix_count=80)
    everything = [f"10.77.{n}.0/24" for n in range(80)]
    with client.websocket_connect("/v1/stream?prefix=10.77.79.0/24") as socket:
        socket.receive_json()
        wait_for(lambda: client.app.state.hub.clients)
        store_changes(owner, [(event, everything, "opened", None)])
        first = events_from(socket, 1)[0]
        assert first["event"]["id"] == event["id"]
    with client.websocket_connect(f"/v1/stream?prefix=10.77.79.0/24&after={first['seq'] - 1}") as socket:
        assert events_from(socket, 1)[0]["seq"] == first["seq"]


def test_resume_has_no_gap_and_no_repeat(client, owner):
    asn = {"asn": 556, "name": "Resume", "country": "US"}
    before = store(owner, body(network=asn))
    missed = [body(network=asn) for _ in range(3)]
    for event in missed:
        store(owner, event)
    wait_for(lambda: client.app.state.hub.latest_seq >= before + 3)

    with client.websocket_connect(f"/v1/stream?asn=556&after={before}") as socket:
        later = body(network=asn)
        store(owner, later)
        found = events_from(socket, 4)

    assert [m["event"]["id"] for m in found] == [e["id"] for e in [*missed, later]]
    assert [m["seq"] for m in found] == sorted({m["seq"] for m in found})


def test_a_client_that_was_away_too_long_is_told(client, owner):
    owner.execute("DELETE FROM event_log WHERE seq <= (SELECT MAX(seq) - 1 FROM event_log)")
    with client.websocket_connect("/v1/stream?after=1") as socket:
        assert socket.receive_json()["type"] == "hello"
        assert socket.receive_json()["type"] == "gap"


def test_subscribe_replaces_the_filter_and_explains_mistakes(client, owner):
    with client.websocket_connect("/v1/stream") as socket:
        socket.receive_json()
        for bad in ("not json", "[]", '{"type": "subscribe", "filter": {"asns": ["x"]}}', '{"type":"subscribe","filter":{"prefixes":["zzz"]}}', "[" * 5000):
            socket.send_text(bad)
            assert socket.receive_json()["type"] == "error"
        socket.send_json({"type": "subscribe", "filter": {"min_severity": "high"}, "pulse": True})
        assert socket.receive_json()["filter"]["min_severity"] == "high"
        loud = body(severity="high")
        store(owner, body(), loud)
        assert events_from(socket, 1)[0]["event"]["id"] == loud["id"]
        publish_pulse(owner, {"at": None, "messages": 1})
        assert socket.receive_json()["type"] == "pulse"


def test_the_stream_refuses_other_websites_and_too_many(client):
    with client.websocket_connect("/v1/stream", headers={"Origin": "https://evil.test"}) as socket:
        with pytest.raises(WebSocketDisconnect) as closed:
            socket.receive_json()
        assert closed.value.code == 4403

    with client.websocket_connect("/v1/stream") as a, client.websocket_connect("/v1/stream") as b, client.websocket_connect("/v1/stream") as c:
        assert {s.receive_json()["type"] for s in (a, b, c)} == {"hello"}
        with client.websocket_connect("/v1/stream") as d, pytest.raises(WebSocketDisconnect) as closed:
            d.receive_json()
        assert closed.value.code == 4429

    wait_for(lambda: not client.app.state.streams.open)


def test_a_binary_frame_is_refused_politely(client):
    with client.websocket_connect("/v1/stream") as socket, pytest.raises(WebSocketDisconnect) as closed:
        socket.send_bytes(b"\x00\x01")
        while True:
            socket.receive_json()
    assert closed.value.code == 1003


def test_a_long_backlog_arrives_whole(client, owner):
    """Longer than a page, so it has to be put together from several."""
    asn = {"asn": 557, "name": "Backlog", "country": "US"}
    start = store(owner, body(network=asn))
    sent = [body(network=asn) for _ in range(7)]
    last = store(owner, *sent)
    wait_for(lambda: client.app.state.hub.latest_seq >= last)
    with client.websocket_connect(f"/v1/stream?asn=557&after={start}") as socket:
        assert [m["event"]["id"] for m in events_from(socket, 7)] == [e["id"] for e in sent]


def test_the_newest_seq_is_never_announced_before_it_is_queued(client):
    import asyncio

    from interdomain.api.feed import Client, Filter

    async def scenario():
        hub = client.app.state.hub
        before = hub.latest_seq
        reader = Client(asyncio.Queue(5), Filter())
        hub.clients.add(reader)
        try:
            hub._read = before + 1  # the thread has fetched it, the loop has not run yet
            assert hub.latest_seq == before
            hub._events([(before + 1, "opened", body(), ["192.0.2.0/24"])])
            assert hub.latest_seq == before + 1 and reader.queue.qsize() == 1
        finally:
            hub.clients.discard(reader)
            hub._read = hub.latest_seq = before

    asyncio.run(scenario())


def test_chatty_clients_are_cut_off(client):
    with client.websocket_connect("/v1/stream") as socket, pytest.raises(WebSocketDisconnect) as closed:
        for _ in range(12):
            socket.send_text("{}")
        while True:
            socket.receive_json()
    assert closed.value.code == 4429


def test_a_slow_reader_is_dropped_not_buffered(client):
    import asyncio

    from interdomain.api.feed import Client, Filter

    async def scenario():
        hub = client.app.state.hub
        slow = Client(asyncio.Queue(2), Filter())
        hub.clients.add(slow)
        try:
            hub._events([(n, "opened", body(), ["192.0.2.0/24"]) for n in range(5)])
            assert slow.verdict[0] == 1013 and slow.queue.qsize() == 2
        finally:
            hub.clients.discard(slow)

    asyncio.run(scenario())


def test_a_restarted_detector_closes_what_it_forgot(owner):
    event = body(started_at="2026-01-01T00:00:00Z")
    store(owner, event)
    assert interrupt_open_events(owner) >= 1
    stored = owner.execute("SELECT body FROM events WHERE id = %s", (event["id"],)).fetchone()[0]
    assert stored["status"] == "closed" and stored["outcome"] == "interrupted"
    assert stored["duration_seconds"] > 86400
    assert interrupt_open_events(owner) == 0


def test_what_the_detector_says_is_what_the_api_serves(client, owner):
    detector = Detector(Reference({"192.0.2.0/24": {100: 100}}, {100: Network(100, "Acme Networks", "ACME", "US")}), Settings(warmup=0, loss_hold=5))
    for at in (0, 1, 9):
        for peer in range(90):
            detector.process({"timestamp": 1_800_000_000 + at, "type": "UPDATE", "host": "rrc00", "peer": str(peer), "withdrawals": ["192.0.2.0/24"] if at == 1 else []})
        changes = detector.tick()
    (event, change), = changes
    described = detector.describe(event)
    store_changes(owner, [(described, sorted(event.prefixes), change, event.spread)])
    assert client.get(f"/v1/events/{event.id}").json() == json.loads(json.dumps({**described, "spread": event.spread}))
