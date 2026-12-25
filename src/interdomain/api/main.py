import asyncio
import base64
import binascii
import ipaddress
import json
import re
import threading
import time
from collections import OrderedDict
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Annotated, Literal

import anyio
import psycopg
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response, WebSocket
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from psycopg_pool import ConnectionPool, PoolTimeout
from pydantic import AwareDatetime, BaseModel, Field, ValidationError, field_validator
from starlette.websockets import WebSocketDisconnect, WebSocketState

from interdomain.api import cards, queries
from interdomain.api.feed import LOG_ROWS, Client, Filter, Hub, clean_prefix, event_message, parse_networks
from interdomain.api.keys import ApiKey, KeyStore
from interdomain.api.limits import ConnectionLimiter, RateLimiter, client_bucket, client_site
from interdomain.api.settings import ApiSettings
from interdomain.config import api_dsn

Kind = Literal["visibility_loss", "origin_change", "flapping"]
Severity = Literal["low", "medium", "high"]

SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Cross-Origin-Resource-Policy": "cross-origin",
    # Nothing here is a page, except the docs, which need their own scripts.
    "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'",
}


# How much more an IPv6 /48 may do than one /64 in it.
SITE_FACTOR = 8


class Cache:
    """Answers identical requests from memory for a few seconds. Concurrent
    misses wait for one query instead of all running it."""

    def __init__(self, max_entries: int = 200):
        self.max_entries = max_entries
        self.entries: OrderedDict[str, tuple[float, object]] = OrderedDict()
        self.edit = threading.Lock()
        self.locks = [threading.Lock() for _ in range(32)]

    def get(self, key: str, seconds: float, load):
        entry = self.entries.get(key)

        if entry and entry[0] > time.monotonic():
            return entry[1]

        with self.locks[hash(key) % len(self.locks)]:
            entry = self.entries.get(key)

            if entry and entry[0] > time.monotonic():
                return entry[1]

            value = load()

            with self.edit:
                self.entries[key] = (time.monotonic() + seconds, value)
                self.entries.move_to_end(key)

                while len(self.entries) > self.max_entries:
                    self.entries.popitem(last=False)

            return value


def _configure(conn: psycopg.Connection) -> None:
    conn.execute("SET statement_timeout = '3s'")
    conn.execute("SET lock_timeout = '1s'")
    conn.execute("SET idle_in_transaction_session_timeout = '5s'")
    conn.commit()


def create_app(settings: ApiSettings | None = None) -> FastAPI:
    settings = settings or ApiSettings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.pool = ConnectionPool(
            api_dsn(), min_size=1, max_size=10, timeout=2, open=False, configure=_configure
        )
        app.state.pool.open(wait=False)
        app.state.keys = KeyStore(app.state.pool)
        app.state.hub = Hub(
            lambda: psycopg.connect(api_dsn(), autocommit=True, keepalives_idle=30, keepalives_interval=10)
        )
        app.state.hub.start(asyncio.get_running_loop())
        yield
        for client in list(app.state.hub.clients):
            client.drop(1012, "Restarting. Reconnect in a few seconds.")
        await asyncio.to_thread(app.state.hub.stop)
        app.state.pool.close()

    app = FastAPI(
        title="Interdomain",
        version="1.0.0",
        description=(
            "BGP events detected from the RIPE NCC's RIS Live feed. Everything describes what "
            "route collectors saw, not why it happened. Works without a key; a key raises the limits."
        ),
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
    )
    app.state.settings = settings
    app.state.cache = Cache()
    app.state.pictures = Cache(max_entries=50)
    app.state.limiter = RateLimiter()
    app.state.streams = ConnectionLimiter(settings.total_streams)
    app.state.site_streams = ConnectionLimiter(settings.total_streams)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["GET", "POST", "DELETE"],
        allow_headers=["Authorization", "Content-Type"],
        expose_headers=["Retry-After"],
        max_age=3600,
    )

    @app.middleware("http")
    async def headers(request: Request, call_next):
        response = await call_next(request)

        for name, value in SECURITY_HEADERS.items():
            response.headers.setdefault(name, value)

        return response

    def unavailable(_request, _exc):
        return JSONResponse(
            {"detail": "The database is not answering. Try again shortly."},
            status_code=503,
            headers={"Retry-After": "5"},
        )

    for error in (PoolTimeout, psycopg.OperationalError):
        app.add_exception_handler(error, unavailable)

    @app.exception_handler(psycopg.DataError)
    async def unreadable(_request, _exc):
        return JSONResponse({"detail": "The database could not read that value."}, status_code=422)

    @app.exception_handler(RequestValidationError)
    async def invalid(_request, exc: RequestValidationError):
        # The default answer echoes the input back; this one does not.
        return JSONResponse(
            {"detail": [{"field": ".".join(str(p) for p in e["loc"][1:]), "problem": e["msg"]} for e in exc.errors()]},
            status_code=422,
        )

    _routes(app)
    return app


# ---------------------------------------------------------------------------
# Who is asking, and how much may they ask
# ---------------------------------------------------------------------------


def _address(connection) -> str:
    # uvicorn has already replaced this with X-Forwarded-For when, and only
    # when, the request came through our own proxy.
    return connection.client.host if connection.client else "unknown"


def _throttle(app: FastAPI, bucket: str, per_second: float, burst: float) -> None:
    wait = app.state.limiter.take(bucket, per_second, burst)

    if wait:
        seconds = max(1, int(wait + 0.999))
        raise HTTPException(429, f"Too many requests. Try again in {seconds}s.", {"Retry-After": str(seconds)})


def identify(app: FastAPI, authorization: str | None, address: str) -> ApiKey | None:
    if not authorization:
        return None

    # Guessing keys costs the same as failing anything else, but separately,
    # so a bad key cannot use up somebody's normal allowance.
    scheme, _, token = authorization.partition(" ")
    key = app.state.keys.check(token.strip()) if scheme.lower() == "bearer" and len(token) < 200 else None

    if key is None:
        _throttle(app, f"badkey:{client_bucket(address)}", 10 / 60, 10)
        raise HTTPException(401, "That key is not valid.", {"WWW-Authenticate": "Bearer"})

    return key


def caller(request: Request, authorization: Annotated[str | None, Header()] = None) -> ApiKey | None:
    app = request.app
    settings: ApiSettings = app.state.settings
    address = _address(request)
    key = identify(app, authorization, address)

    if key:
        _throttle(app, f"key:{key.id}", settings.key_per_minute / 60, settings.burst * 5)
    else:
        _throttle(app, f"ip:{client_bucket(address)}", settings.anonymous_per_minute / 60, settings.burst)

        if site := client_site(address):
            _throttle(app, f"site:{site}", settings.anonymous_per_minute / 60 * SITE_FACTOR, settings.burst * SITE_FACTOR)

    return key


Caller = Annotated[ApiKey | None, Depends(caller)]


EVENT_ID = re.compile(r"ev_[0-9a-f]{12}")


def _cursor(event: dict) -> str:
    return base64.urlsafe_b64encode(f"{event['started_at']}|{event['id']}".encode()).decode().rstrip("=")


def _parse_cursor(value: str | None) -> tuple[datetime, str] | None:
    if value is None:
        return None

    try:
        at, _, event_id = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4)).decode().partition("|")
        moment = datetime.fromisoformat(at)

        if moment.tzinfo is None or not EVENT_ID.fullmatch(event_id):
            raise ValueError

        return moment, event_id
    except (ValueError, binascii.Error):
        raise HTTPException(422, "That cursor is not one of ours.") from None


def _parse_prefix(value: str) -> str:
    try:
        return clean_prefix(value)
    except ValueError:
        raise HTTPException(422, "Expected an IP address or prefix, like 192.0.2.0/24.") from None


class NewKey(BaseModel):
    label: str = Field(min_length=1, max_length=60, pattern=r"^[^\x00-\x1f\x7f]+$")

    @field_validator("label")
    @classmethod
    def _label(cls, value):
        if not value.strip():
            raise ValueError("give the key a name")
        return value.strip()


def sse_message(message: dict, text: str) -> str:
    identity = f"id: {message['seq']}\n" if message["type"] == "event" else ""
    return f"{identity}event: {message['type']}\ndata: {text}\n\n"


SIGNS = {"visibility_loss": "o", "origin_change": "*", "flapping": "~"}


def tail_line(message: dict, _text: str) -> str | None:
    kind = message["type"]

    if kind == "hello":
        return "Listening. o lost visibility, * new origin, ~ flapping. Times are UTC.\n"

    if kind == "gap":
        return f"-- {message['detail']}\n"

    if kind == "heartbeat":
        return ""  # nothing to see, but it finds out whether anyone is there

    if kind != "event" or message["change"] == "updated":
        return None

    event = message["event"]

    if event["outcome"] == "interrupted":
        return None  # we stopped watching; nothing happened

    return f"{event['updated_at'][11:16]} {SIGNS[event['kind']]} {event['summary']}\n"


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


def _routes(app: FastAPI) -> None:
    settings: ApiSettings = app.state.settings

    def cached(key: str, seconds: float, load):
        def run():
            with app.state.pool.connection() as conn:
                return load(conn)

        return app.state.cache.get(key, seconds, run)

    @app.get("/livez", include_in_schema=False)
    def livez():
        return {"status": "ok"}

    @app.get("/readyz", include_in_schema=False)
    @app.get("/health", include_in_schema=False)
    def readyz():
        def check(conn):
            conn.execute("SELECT 1 FROM events LIMIT 1")
            return {"status": "ok"}

        return cached("ready", 2, check)

    @app.get("/v1/status")
    def status(_caller: Caller):
        """How fresh the feed is, and what the last hour looked like."""
        return cached("status", 2, lambda conn: queries.status(conn, app.state.hub.healthy))

    @app.get("/v1/activity")
    def activity(_caller: Caller, minutes: Annotated[int, Query(ge=5, le=180)] = 60):
        """Updates per minute, and the events that started in them. A null
        minute is a gap in our data."""
        return cached(
            f"activity:{minutes}",
            5,
            lambda conn: {"minutes": queries.activity(conn, minutes), "events": queries.marks(conn, minutes)},
        )

    @app.get("/v1/events")
    def events(
        _caller: Caller,
        kind: Kind | None = None,
        min_severity: Severity = "low",
        asn: Annotated[int | None, Query(ge=0, le=4294967295)] = None,
        prefix: Annotated[str | None, Query(max_length=50)] = None,
        country: Annotated[str | None, Query(pattern="^[A-Za-z]{2}$")] = None,
        status: Literal["open", "closed"] | None = None,
        since: AwareDatetime | None = None,
        until: AwareDatetime | None = None,
        order: Literal["newest", "impact"] = "newest",
        cursor: Annotated[str | None, Query(max_length=120)] = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 50,
    ):
        """Newest first. Pass next_cursor back as cursor for the next page.
        order=impact puts the largest first, and has no further pages."""
        arguments = dict(
            kind=kind,
            min_severity=min_severity,
            asn=asn,
            prefix=_parse_prefix(prefix) if prefix else None,
            country=country.upper() if country else None,
            is_open=None if status is None else status == "open",
            before=_parse_cursor(cursor),
            since=since,
            until=until,
            by_impact=order == "impact",
            limit=limit,
        )

        if cursor:
            # Old pages are rarely asked for twice, and there are many of them.
            with app.state.pool.connection() as conn:
                found = queries.events(conn, **arguments)
        else:
            found = cached(f"events:{arguments}", 2, lambda conn: queries.events(conn, **arguments))

        return {"events": found, "next_cursor": _cursor(found[-1]) if len(found) == limit and order == "newest" else None}

    def find_event(event_id: str) -> dict:
        if not EVENT_ID.fullmatch(event_id):
            raise HTTPException(404, "No event with that id.")

        found = cached(f"event:{event_id}", 2, lambda conn: queries.event(conn, event_id))

        if found is None:
            raise HTTPException(404, "No event with that id. Events are kept for 30 days.")

        return found

    @app.get("/v1/events/{event_id}")
    def event(_caller: Caller, event_id: str):
        return find_event(event_id)

    @app.get("/v1/events/{event_id}/card.png", response_class=Response)
    def event_card(_caller: Caller, event_id: str):
        """A 1200 by 630 picture of the event, for link previews."""
        found = find_event(event_id)
        key = f"card:{event_id}:{found['updated_at']}"
        image = app.state.pictures.get(key, 600, lambda: cards.picture(found))
        return Response(image, media_type="image/png", headers={"Cache-Control": "public, max-age=60"})

    @app.get("/preview/event/{event_id}", include_in_schema=False)
    def event_preview(_caller: Caller, event_id: str):
        """nginx sends link-preview robots here instead of to the app."""
        return HTMLResponse(cards.page(find_event(event_id), settings.site))

    @app.get("/v1/networks/{asn}")
    def network(_caller: Caller, asn: int):
        found = (
            cached(f"network:{asn}", 30, lambda conn: queries.network(conn, asn))
            if 0 <= asn <= 4294967295
            else None
        )

        if found is None:
            raise HTTPException(404, "We don't know an AS with that number.")

        return found

    @app.get("/v1/prefixes/{prefix:path}")
    def prefix(_caller: Caller, prefix: str):
        """Who normally announces this address space, and its recent events."""
        wanted = _parse_prefix(prefix)
        return cached(
            f"prefix:{wanted}",
            10,
            lambda conn: {
                "prefix": wanted,
                "routes": queries.prefix_origins(conn, wanted),
                "events": queries.events(conn, prefix=wanted, limit=20),
            },
        )

    @app.get("/v1/search")
    def search(_caller: Caller, q: Annotated[str, Query(min_length=1, max_length=60, pattern=r"^[^\x00-\x1f]+$")]):
        return cached(f"search:{q.strip().lower()}", 60, lambda conn: queries.search(conn, q))

    @app.get("/v1/me/network")
    def my_network(request: Request, _caller: Caller):
        """The network your request came from. Looked up, not stored."""
        address = _address(request)

        try:
            public = ipaddress.ip_address(address).is_global
        except ValueError:
            public = False

        if not public:
            return {"network": None}

        with app.state.pool.connection() as conn:
            routes = queries.prefix_origins(conn, address)

        return {"network": routes[0]["network"] if routes else None}

    # -- keys --------------------------------------------------------------

    @app.post("/v1/keys", status_code=201)
    def create_key(request: Request, response: Response, body: NewKey, _caller: Caller):
        """Create a key. The full key is in this answer and nowhere else."""
        origin = request.headers.get("origin")

        if origin and origin not in settings.site_origins:
            raise HTTPException(403, "Keys can't be created from other websites.")

        address = _address(request)
        _throttle(app, f"newkey:{client_bucket(address)}", settings.keys_per_day / 86400, settings.keys_per_day)

        if site := client_site(address):
            most = settings.keys_per_day * SITE_FACTOR
            _throttle(app, f"newkey-site:{site}", most / 86400, most)

        key, token = app.state.keys.create(body.label)
        response.headers["Cache-Control"] = "no-store"
        return {"id": key.id, "label": key.label, "key": token}

    def need_key(key: Caller) -> ApiKey:
        if key is None:
            raise HTTPException(401, "Send the key as: Authorization: Bearer idk_...", {"WWW-Authenticate": "Bearer"})

        return key

    @app.get("/v1/keys/current")
    def current_key(key: Annotated[ApiKey, Depends(need_key)]):
        return {
            "id": key.id,
            "label": key.label,
            "requests_per_minute": settings.key_per_minute,
            "streams": settings.key_streams,
        }

    @app.delete("/v1/keys/current", status_code=204)
    async def revoke_key(key: Annotated[ApiKey, Depends(need_key)]):
        """Revoke the key this request is signed with, and hang up its streams."""
        await asyncio.to_thread(app.state.keys.revoke, key)
        app.state.hub.drop_key(key.id)

    # -- stream ------------------------------------------------------------

    def stream_filter(params) -> tuple[Filter, int | None, bool]:
        """Read the same options from a query string or a subscribe message."""
        lists = {
            "kinds": params.getlist("kind"),
            "asns": params.getlist("asn"),
            "prefixes": params.getlist("prefix"),
            "countries": params.getlist("country"),
        }
        wanted = Filter(**lists, min_severity=params.get("min_severity") or "low")
        after, last = params.get("after"), params.get("last")

        if after:
            after = int(after)
        elif last:
            # Start with the newest few, for people trying it out.
            after = max(0, app.state.hub.latest_seq - min(max(int(last), 0), 100))
        else:
            after = None

        return wanted, after, params.get("pulse") in ("1", "true")

    def replay_page(after: int, up_to: int) -> list[tuple[int, str, dict, list[str]]]:
        with app.state.pool.connection() as conn:
            return conn.execute(
                LOG_ROWS + "WHERE log.seq > %s AND log.seq <= %s ORDER BY log.seq LIMIT %s",
                (after, up_to, settings.replay_page),
            ).fetchall()

    def oldest_seq() -> int | None:
        with app.state.pool.connection() as conn:
            return conn.execute("SELECT MIN(seq) FROM event_log").fetchone()[0]

    async def outgoing(client: Client, key: ApiKey | None, after: int | None):
        """Everything one client should receive, in order and without gaps:
        joined to the hub first, then replayed, then live."""
        hub: Hub = app.state.hub
        # No await between these two, so nothing can slip in between.
        sent = hub.latest_seq
        hub.clients.add(client)

        try:
            if key and await asyncio.to_thread(app.state.keys.check, client.token) is None:
                client.drop(4401, "This key was revoked.")
                return

            yield json.dumps(
                {
                    "type": "hello",
                    "seq": sent,
                    "heartbeat_seconds": settings.heartbeat_seconds,
                    "key": key.id if key else None,
                }
            )

            if after is not None and after < sent:
                oldest = await asyncio.to_thread(oldest_seq)

                if oldest is not None and after < oldest - 1:
                    yield json.dumps(
                        {
                            "type": "gap",
                            "oldest_seq": oldest,
                            "detail": "You were away longer than the log reaches. /v1/events has the rest.",
                        }
                    )

                while after < sent and client.verdict is None:
                    page = await asyncio.to_thread(replay_page, after, sent)

                    for seq, change, body, prefixes in page:
                        if client.filter.matches(body, parse_networks(prefixes)):
                            yield json.dumps(event_message(seq, change, body))

                    if len(page) < settings.replay_page:
                        break

                    after = page[-1][0]

            deadline = time.monotonic() + settings.stream_max_seconds

            while client.verdict is None:
                if time.monotonic() > deadline:
                    client.drop(1000, "Six hours is the limit for one connection. Reconnect to carry on.")
                    break

                try:
                    seq, text = await asyncio.wait_for(client.queue.get(), settings.heartbeat_seconds)
                except asyncio.TimeoutError:
                    pulse_age = time.monotonic() - hub.last_pulse_at if hub.last_pulse else None
                    yield json.dumps(
                        {
                            "type": "heartbeat",
                            "seq": hub.latest_seq,
                            "feed_age_seconds": round(pulse_age, 1) if pulse_age is not None else None,
                        }
                    )
                    continue

                # Joined before the replay, so a few may be queued twice.
                if client.verdict is None and (seq == 0 or seq > sent):
                    yield text
        finally:
            hub.clients.discard(client)

    def admit(key: ApiKey | None, address: str) -> bool:
        """Take a slot, or say no. Every yes needs one leave()."""
        slots: ConnectionLimiter = app.state.streams

        if key:
            return slots.acquire(f"key:{key.id}", settings.key_streams)

        if not slots.acquire(f"ip:{client_bucket(address)}", settings.anonymous_streams):
            return False

        site = client_site(address)

        if site and not app.state.site_streams.acquire(site, settings.anonymous_streams * SITE_FACTOR):
            slots.release(f"ip:{client_bucket(address)}")
            return False

        return True

    def leave(key: ApiKey | None, address: str) -> None:
        if key:
            return app.state.streams.release(f"key:{key.id}")

        app.state.streams.release(f"ip:{client_bucket(address)}")

        if site := client_site(address):
            app.state.site_streams.release(site)

    def bearer(authorization: str | None) -> str:
        return (authorization or "").partition(" ")[2].strip()

    def follow(request: Request, key: ApiKey | None, write, media_type: str) -> StreamingResponse:
        """The feed over plain HTTP. `write` turns a message into text, or into
        None to leave it out."""
        try:
            wanted, after, pulse = stream_filter(request.query_params)
            last_id = request.headers.get("last-event-id")
            after = int(last_id) if last_id else after
        except ValidationError as exc:
            raise HTTPException(422, exc.errors()[0]["msg"]) from None
        except ValueError:
            raise HTTPException(422, "after and last must be numbers.") from None

        address = _address(request)

        if not admit(key, address):
            raise HTTPException(429, "Too many open streams.", {"Retry-After": "30"})

        client = Client(
            asyncio.Queue(settings.stream_queue),
            wanted,
            pulse,
            key.id if key else None,
            bearer(request.headers.get("authorization")),
        )

        async def body():
            try:
                async for text in outgoing(client, key, after):
                    line = write(json.loads(text), text)

                    if line is not None:
                        yield line
            finally:
                leave(key, address)

        return StreamingResponse(
            body(), media_type=media_type, headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"}
        )

    @app.get("/v1/sse")
    async def sse(request: Request, key: Caller):
        """The same feed as server-sent events, for EventSource."""
        return follow(request, key, sse_message, "text/event-stream")

    @app.get("/v1/tail")
    async def tail(request: Request, key: Caller):
        """The same feed for people: one sentence a line, to leave open in a
        terminal. Beginnings and ends only."""
        return follow(request, key, tail_line, "text/plain; charset=utf-8")

    @app.websocket("/v1/stream")
    async def stream(websocket: WebSocket):
        async def refuse(code: int, reason: str) -> None:
            # Accept first: a browser cannot read why a handshake was refused.
            await websocket.accept()
            await websocket.close(code, reason)

        # Any site may read the public feed over REST. For sockets, which hold
        # resources, other people's pages have to run their own connection.
        origin = websocket.headers.get("origin")

        if origin and origin not in settings.site_origins:
            return await refuse(4403, "Open this from your server, not from another website.")

        address = _address(websocket)

        try:
            _throttle(app, f"connect:{client_bucket(address)}", 1, 30)
            key = await asyncio.to_thread(identify, app, websocket.headers.get("authorization"), address)
            wanted, after, pulse = stream_filter(websocket.query_params)
        except HTTPException as exc:
            return await refuse(4401 if exc.status_code == 401 else 4429, str(exc.detail))
        except ValidationError as exc:
            return await refuse(4400, exc.errors()[0]["msg"][:120])
        except ValueError:
            return await refuse(4400, "after and last must be numbers.")
        except (PoolTimeout, psycopg.Error):
            return await refuse(1013, "The database is not answering. Try again shortly.")

        if not admit(key, address):
            return await refuse(4429, "Too many open streams.")

        client = Client(
            asyncio.Queue(settings.stream_queue),
            wanted,
            pulse,
            key.id if key else None,
            bearer(websocket.headers.get("authorization")),
        )

        async def listen() -> None:
            """Handle subscribe messages. A new one replaces the filter."""
            while True:
                frame = await websocket.receive()

                if frame["type"] == "websocket.disconnect":
                    raise WebSocketDisconnect(frame.get("code") or 1005)

                text = frame.get("text")

                if text is None:
                    return client.drop(1003, "Send JSON as text, not binary.")

                if app.state.limiter.take(f"message:{id(client)}", 0.5, 10):
                    return client.drop(4429, "Too many messages.")

                try:
                    message = json.loads(text)

                    if not isinstance(message, dict) or message.get("type") != "subscribe":
                        raise ValueError('Expected {"type": "subscribe", "filter": {...}}.')

                    client.filter = Filter.model_validate(message.get("filter") or {})
                    client.pulse = message.get("pulse") is True
                    answer = {"type": "subscribed", "filter": client.filter.model_dump(), "pulse": client.pulse}
                except ValidationError as exc:
                    problem = exc.errors()[0]
                    answer = {"type": "error", "detail": f"{'.'.join(map(str, problem['loc']))}: {problem['msg']}"}
                except (ValueError, RecursionError) as exc:
                    answer = {"type": "error", "detail": str(exc)[:200]}

                try:
                    client.queue.put_nowait((0, json.dumps(answer)))
                except asyncio.QueueFull:
                    return client.drop(1013, "Too slow.")

        async def talk() -> None:
            async for text in outgoing(client, key, after):
                # A reader that stops reading must not hold the slot for ever.
                await asyncio.wait_for(websocket.send_text(text), timeout=20)

        try:
            await websocket.accept()

            async with anyio.create_task_group() as group:

                async def until_done(work) -> None:
                    """Whichever of these ends first ends the connection."""
                    try:
                        await work()
                    except (WebSocketDisconnect, asyncio.TimeoutError, RuntimeError):
                        pass  # the other side is gone
                    finally:
                        group.cancel_scope.cancel()

                for work in (listen, talk, client.gone):
                    group.start_soon(until_done, work)

            code, reason = client.verdict or (1000, "")

            if websocket.application_state == WebSocketState.CONNECTED and websocket.client_state == WebSocketState.CONNECTED:
                try:
                    await websocket.close(code, reason)
                except RuntimeError:
                    pass
        finally:
            leave(key, address)


app = create_app()
