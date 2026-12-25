# Interdomain

Interdomain watches BGP, the protocol networks use to tell each other which IP
addresses they can reach, and reports when something changes: a network whose
prefixes were withdrawn, a prefix announced by a different network, or a route
that keeps flapping.

The data comes from RIPE NCC's RIS Live, about 4,500 messages or 10,000 route
changes a second. The result is a few events a minute, on a website and as a feed
you can subscribe to.

```bash
curl -N "http://127.0.0.1:8080/v1/tail?last=9"
```

```text
10:41 o Google LLC lost 1 of its 207 prefixes.
10:44 o Google LLC lost 1 of its 207 prefixes, now restored.
```

## What it detects

| Kind | Rule | Compared with |
|---|---|---|
| `visibility_loss` | At least 60% of the peers that normally carry a prefix have withdrawn it for two minutes | [RIS whois dump](https://www.ris.ripe.net/dumps/) |
| `origin_change` | A prefix, or part of one, is announced by a network that doesn't normally announce it, seen by 10 peers in 5 networks on 3 collectors | RIS whois dump and RPKI |
| `flapping` | A quarter of its peers each see a prefix withdrawn 4 times in ten minutes | |

A peer is a router that feeds one of RIPE's route collectors. Events include how
many peers saw them. They aren't labelled as hijacks or outages, because routing
data alone can't confirm either.

## Architecture

```mermaid
flowchart LR
    RIS["RIPE RIS Live"] --> P["Producer"] --> K[("Kafka")]
    REF["RIPE baselines,<br/>AS names, RPKI"] --> D
    K --> D["Detector<br/>(in memory)"]
    K --> C["Consumer"]
    D -->|"events, feed log,<br/>NOTIFY"| PG[("Postgres")]
    C -->|"minute counts,<br/>2 h of raw rows"| PG
    PG --> API["FastAPI<br/>REST, websocket, SSE"] --> N["nginx + React site"]
```

- The detector runs in memory and stores only withdrawn routes. It uses about
  1.3 GB, mostly for the baseline, and a few percent of one core. Memory doubles
  briefly when the baseline is renewed every eight hours.
- Every change to an event gets a sequence number, so clients can reconnect and
  pick up where they stopped.
- The API holds one Postgres `LISTEN` connection for all clients and disconnects
  clients that can't keep up.
- The consumer stores its Kafka offset in the same transaction as the data, so
  batches aren't counted twice after a crash.

See [docs/architecture.md](docs/architecture.md) for details,
[docs/decisions.md](docs/decisions.md) for the reasoning and
[docs/api.md](docs/api.md) for the API.

## Run it

You need Docker with about 8 GB of memory.

```bash
cp .env.example .env     # then set the two passwords in it
docker compose --profile app up -d --build
```

The site is at <http://127.0.0.1:8080>. The first events appear after about
15 minutes, once the detector has collected enough data.

Read [docs/deploy.md](docs/deploy.md) before making it public.

## Development

Python 3.13 and Node 22.

```bash
python -m venv .venv && . .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
docker compose up -d postgres kafka
python scripts/init_db.py

python scripts/run_producer.py       # each in its own terminal
python scripts/run_consumer.py
python scripts/run_detector.py
python scripts/run_maintenance.py
uvicorn interdomain.api.main:app --app-dir src --reload

cd frontend && npm ci && npm run dev             # http://127.0.0.1:5173
```

Tests:

```bash
python -m pytest                     # pure logic
docker run --rm -d -p 127.0.0.1:5433:5432 -e POSTGRES_PASSWORD=test postgres:17
TEST_DATABASE_URL=postgresql://postgres:test@127.0.0.1:5433/postgres python -m pytest
cd frontend && npm test && npm run lint
```

## Related projects

[Cloudflare Radar](https://radar.cloudflare.com/routing) and
[bgp.tools](https://bgp.tools) cover much more. If you run a network and want
alerts for your own prefixes, use [BGPalerter](https://github.com/nttgin/BGPalerter).

## Credits

Routing data, baselines and AS names come from the
[RIPE NCC's Routing Information Service](https://www.ripe.net/analyse/internet-measurements/routing-information-service-ris/).
RPKI data comes from [rpki-client](https://console.rpki-client.org/). Neither
endorses or is affiliated with this project.
