# Interdomain

The internet's routing, minus the noise.

Networks tell each other which addresses they can reach over BGP. The RIPE NCC
listens in around the world and publishes everything it hears: about 4,500
messages, or 10,000 route changes, every second. Interdomain reads all of it
and keeps the few things that mean something: a network that dropped
off, a prefix announced by the wrong network, a route that won't sit still.

You can look at them on a page, or have them pushed to you:

```bash
curl -N "http://127.0.0.1:8080/v1/tail?last=9"
```

```text
10:41 o Google LLC lost 1 of its 207 prefixes.
10:44 o Google LLC lost 1 of its 207 prefixes, and got it back.
```

## What it reports

| Kind | When | Checked against |
|---|---|---|
| `visibility_loss` | At least 60% of the vantage points that normally carry a prefix withdraw it, and it stays that way for two minutes | [RIS whois dump](https://www.ris.ripe.net/dumps/): who normally announces each prefix, and how many peers normally see it |
| `origin_change` | A prefix, or a piece of one, is announced by a network that doesn't normally announce it, seen by 10 peers in 5 networks on 3 collectors | The same baseline, and RPKI |
| `flapping` | A quarter of its peers each see a prefix withdrawn 4 times in ten minutes | |

Every event says how many vantage points agree. None of them says "hijack" or
"outage": a route can't tell you that. The site's "How it works" page lists what
this approach is blind to.

## How it fits together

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

- **The detector keeps only what is broken.** Its state is "who has withdrawn
  what", compared with RIPE's published normal, so it needs no table dump and
  can judge minutes after starting. It uses about 1.3 GB, nearly all of it the
  baseline (twice that for a moment every eight hours), and a few percent of
  one core.
- **The feed is a log.** Every change to an event is a row with a sequence
  number, written in one transaction with the event. Clients resume from a
  number, and are told if they were away longer than the log reaches.
- **One listener, many clients.** The API holds one Postgres `LISTEN` and fans
  out. A client that can't keep up is disconnected, not buffered.
- **Batches count once.** The consumer stores its Kafka offset in the same
  transaction as the data, and recognises a batch whose commit it never heard
  back about.

More in [docs/architecture.md](docs/architecture.md), and the reasons in
[docs/decisions.md](docs/decisions.md). The API is described in
[docs/api.md](docs/api.md).

## Run it

Needs Docker with about 8 GB of memory to give.

```bash
cp .env.example .env     # then set the two passwords in it
docker compose --profile app up -d --build
```

The site is at <http://127.0.0.1:8080>. The first events appear after 15 minutes,
because the detector listens before it speaks.

To put it on the internet, read [docs/deploy.md](docs/deploy.md) first.

## Work on it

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

## Related work

[Cloudflare Radar](https://radar.cloudflare.com/routing) and
[bgp.tools](https://bgp.tools) show far more. [BGPalerter](https://github.com/nttgin/BGPalerter)
watches your own prefixes and is what you should run if you operate a network.
Interdomain is for the step before that: a small feed of events anyone can read
or subscribe to.

## Credits

Routing data, baselines and AS names come from the
[RIPE NCC's Routing Information Service](https://www.ripe.net/analyse/internet-measurements/routing-information-service-ris/).
RPKI data comes from [rpki-client](https://console.rpki-client.org/). Neither
endorses or is affiliated with this project.
