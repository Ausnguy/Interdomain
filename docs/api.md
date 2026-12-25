# API

Base address: wherever the site is. Everything is JSON. No key is needed; a key
raises the limits. `/openapi.json` has every parameter.

## Reading

| | |
|---|---|
| `GET /v1/status` | How fresh the feed is, and totals for the last hour |
| `GET /v1/events` | Newest first. Filters: `kind`, `min_severity`, `asn`, `prefix`, `country`, `status`, `since`, `until`. Pages: `limit`, `cursor`. `order=impact` puts the largest first |
| `GET /v1/events/{id}` | One event. Kept for 30 days. `spread` says when each vantage point saw it, by collector |
| `GET /v1/events/{id}/card.png` | A picture of it, for link previews |
| `GET /v1/networks/{asn}` | Name, country, prefixes it normally announces, 30 days of event counts |
| `GET /v1/prefixes/{prefix}` | Who normally announces it, or space that covers it, and its events |
| `GET /v1/search?q=` | Networks by name, AS number or IP address |
| `GET /v1/activity` | Updates per minute. `null` is a gap in our data, not a quiet minute |

## The live feed

`/v1/stream` is a websocket. `/v1/sse` is the same thing as server-sent events.
`/v1/tail` is for people: one plain sentence when an event begins and when it
ends. All three take the same query parameters, repeated for more than one value:

| | |
|---|---|
| `kind`, `asn`, `prefix`, `country` | Any of the values may match; different parameters must all match |
| `min_severity` | `low` (default), `medium`, `high` |
| `after` | Replay everything after this `seq`, then carry on live |
| `last` | Replay the newest few (at most 100), then carry on live |
| `pulse` | `1` to also get the raw update counts once a second |

Messages have a `type`:

- `hello`: connected. `seq` is the newest number in the log.
- `event`: `seq`, `change` (`opened`, `updated`, `closed`) and the whole `event`.
- `heartbeat`: every 15 seconds without events. `feed_age_seconds` tells a quiet
  internet from a broken feed.
- `gap`: you asked for more than we keep. `oldest_seq` is where the log begins.
  Fill in from `/v1/events`.
- `subscribed`, `error`: answers to a `subscribe` message.

Over the websocket you can replace the filter without reconnecting:

```json
{"type": "subscribe", "filter": {"kinds": ["origin_change"], "asns": [13335], "min_severity": "medium"}}
```

Delivery is at least once. Match events on `id`, order them on `seq`.

Close codes: `1003` you sent binary; `1013` you were too slow, reconnect with `after`; `1012` we are
restarting; `4400` bad filter; `4401` bad or revoked key; `4403` opened from
another website; `4429` too many streams or messages.

## Limits

| | No key | Key |
|---|---|---|
| Requests a minute | 240 | 1,200 |
| Open streams | 10 | 20 |

Over the limit you get `429` with `Retry-After`.

## Keys

`POST /v1/keys` with `{"label": "Office bot"}` returns the key once. Send it as
`Authorization: Bearer idk_...`, never in a URL. `DELETE /v1/keys/current`
revokes the key that signs the request and closes its streams.
