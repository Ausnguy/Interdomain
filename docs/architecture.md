# Architecture

## Processes

| Process | Reads | Writes | If it stops |
|---|---|---|---|
| `run_producer.py` | RIS Live, over four connections with a share of the collectors each | Kafka | A hole in the data. It reconnects by itself, and tells the detector which collectors it was deaf to. |
| `run_consumer.py` | Kafka | `bgp_events`, `bgp_minute_stats`, `bgp_prefix_*` | Catches up from its stored offset. |
| `run_detector.py` | Kafka, reference files | `events`, `event_log`, `networks`, `routes`, `detector_state` | Open events are closed as `interrupted`; it learns for 15 minutes again. |
| `run_maintenance.py` | | partitions, retention | Old rows pile up. |
| API | Postgres | `api_keys` only | The site is down; no data is lost. |

## Detection

`processing/detector.py` is pure: messages in, events out, time taken from the
messages. That is what makes it testable and replayable.

State is kept per *vantage point*, one router feeding one collector.

- **What is normal** comes from RIPE's RIS whois dump, rebuilt every eight hours:
  each prefix, its origin AS, and the number of peers that carry it. This is the
  denominator in "320 of 326 vantage points".
- **A withdrawal** by a peer is remembered until that peer announces the prefix
  again. A silent peer is unknown, not a vote.
- **A session going down** removes that peer's votes. Its silence says nothing
  about any prefix.
- **A hole in our own feed** of 20 seconds or more clears everything: routes may
  have come back unseen, and a ghost outage is worse than a missed one.
- **RPKI** is renewed every ten minutes, and within two when an origin looks
  forbidden. Owners change RPKI shortly before they move a prefix, so an old copy
  turns planned moves into accusations. Open events are judged again each time.
- **An unusual origin** counts only while vantage points say it, so an origin
  change ends when the route does. One that lasts six hours is taken as the new
  normal until the next baseline.
- **Coverage** is checked for every lost prefix: a broader route that is still up
  makes it a low-severity event, whatever its size.
- **What starts during the first 15 minutes** isn't dropped. If it is still going
  on when the detector starts talking, it is reported with its real start.
- **RIPE's own beacons**, which announce and withdraw on schedule, are ignored.

## The feed

`event_log.seq` orders everything. The detector is its only writer and writes in
one transaction at a time, so a lower number never appears after a higher one.
That is what makes "resume after seq" safe. If a second writer is ever added,
this has to be revisited.

A client joins the live fan-out first and replays second, and drops anything it
has seen, so there is no gap between the two.

## Security

- The API logs in as `interdomain_api`, which can read the tables behind the
  public endpoints and insert into or revoke rows of `api_keys`. It can't write
  events or read raw data. `storage/roles.py` is the whole list.
- Keys are 256 random bits. Only a SHA-256 of them is stored.
- Rate limits are per IPv4 address, per IPv6 /64, or per key, in memory. This is
  why there is exactly one API process.
- The visitor's address comes from `X-Forwarded-For`, which our own nginx
  overwrites. nginx believes `CF-Connecting-IP` only from `TRUSTED_PROXY`.
- No addresses are logged or stored.
