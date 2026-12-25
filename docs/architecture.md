# Architecture

## Processes

| Process | Reads | Writes | If it stops |
|---|---|---|---|
| `run_producer.py` | RIS Live, over four connections with a share of the collectors each | Kafka | Updates are missed. It reconnects and tells the detector which collectors were affected. |
| `run_consumer.py` | Kafka | `bgp_events`, `bgp_minute_stats`, `bgp_prefix_*` | Catches up from its stored offset. |
| `run_detector.py` | Kafka, reference files | `events`, `event_log`, `networks`, `routes`, `detector_state` | Open events are closed as `interrupted`, and nothing is reported for 15 minutes after the restart. |
| `run_maintenance.py` | | partitions, retention | Old rows aren't deleted. |
| API | Postgres | `api_keys` only | The site is down. No data is lost. |

## Detection

`processing/detector.py` takes messages in and returns events, using the time in
the messages. It does no I/O, so it can be tested and run on recordings. State is
kept per peer, meaning one router feeding one collector.

- The baseline comes from RIPE's RIS whois dump, rebuilt every eight hours:
  each prefix, its origin AS, and the number of peers that carry it. This is
  the 326 in "320 of 326 peers".
- A withdrawal is remembered until the same peer announces the prefix again. Peers
  that send nothing aren't counted.
- When a peer's session goes down, its withdrawals are dropped.
- A gap of 20 seconds or more in our own feed clears all state, because routes may
  have returned in the meantime.
- RPKI data is renewed every ten minutes, or within two when an origin looks
  invalid. Owners often update RPKI shortly before moving a prefix, so old data
  would mark planned moves as invalid. Open events are checked again each time.
- An origin change ends when peers stop seeing the new origin. After six hours it's
  treated as normal until the next baseline.
- If a less specific route still covers a lost prefix, the event is low severity.
- Events that begin in the first 15 minutes after startup and are still open at the
  end of them are reported with their real start time.
- RIPE's routing beacons, which announce and withdraw on a schedule, are ignored.

## The feed

Messages are ordered by `event_log.seq`. The detector is the only writer and writes
one transaction at a time, so a lower number never appears after a higher one and
clients can safely resume from the last one they saw. A second writer would break
this.

A client is added to the live feed before the backlog is sent, and duplicates are
skipped, so nothing is missed in between.

## Security

- The API logs in as `interdomain_api`, which can read the tables behind the
  public endpoints and insert into or revoke rows of `api_keys`. It can't write
  events or read raw data. The grants are in `storage/roles.py`.
- Keys are 256 random bits. Only the SHA-256 hash is stored.
- Rate limits are per IPv4 address, per IPv6 /64, or per key, in memory, so
  there can only be one API process.
- The visitor's address comes from `X-Forwarded-For`, which our own nginx
  overwrites. nginx only accepts `CF-Connecting-IP` from `TRUSTED_PROXY`.
- IP addresses aren't logged or stored.
