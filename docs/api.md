# API

The API is served from the same address as the site and returns JSON. You don't
need a key, but having one raises the limits. All parameters are in
`/openapi.json`.

## HTTP endpoints

| | |
|---|---|
| `GET /v1/status` | Feed delay and totals for the last hour |
| `GET /v1/events` | Newest first. Filters: `kind`, `min_severity`, `asn`, `prefix`, `country`, `status`, `since`, `until`. Pages: `limit`, `cursor`. `order=impact` puts the largest first |
| `GET /v1/events/{id}` | One event, kept for 30 days. `spread` has the time each peer saw it, by collector |
| `GET /v1/events/{id}/card.png` | Image for link previews |
| `GET /v1/networks/{asn}` | Name, country, prefixes it normally announces, 30 days of event counts |
| `GET /v1/prefixes/{prefix}` | Usual origin of the prefix or of a covering prefix, and its events |
| `GET /v1/search?q=` | Networks by name, AS number or IP address |
| `GET /v1/activity` | Updates per minute. `null` means no data for that minute |

## The live feed

`/v1/stream` is a websocket, `/v1/sse` sends the same messages as server-sent
events, and `/v1/tail` prints a line of text when an event opens or closes. All
three take the same query parameters. Repeat a parameter to pass several values.

| | |
|---|---|
| `kind`, `asn`, `prefix`, `country` | Matches any of the values given. Different parameters are combined with AND |
| `min_severity` | `low` (default), `medium`, `high` |
| `after` | Send everything after this `seq`, then continue live |
| `last` | Send the newest messages (at most 100), then continue live |
| `pulse` | `1` to also get raw update counts every second |

Messages have a `type`:

- `hello`: connected. `seq` is the newest number in the log.
- `event`: `seq`, `change` (`opened`, `updated`, `closed`) and the whole `event`.
- `heartbeat`: every 15 seconds without events. If
  `feed_age_seconds` keeps growing, our source feed has stopped.
- `gap`: some of the messages you asked for have been deleted. `oldest_seq` is
  the first one available. Use `/v1/events` for the rest.
- `subscribed`, `error`: answers to a `subscribe` message.

Over the websocket you can replace the filter without reconnecting:

```json
{"type": "subscribe", "filter": {"kinds": ["origin_change"], "asns": [13335], "min_severity": "medium"}}
```

A message can be delivered more than once. Use `id` to match events and `seq` to
order messages.

| Close code | Reason |
|---|---|
| `1003` | Binary message received |
| `1012` | Server restarting |
| `1013` | Client too slow, reconnect with `after` |
| `4400` | Invalid filter |
| `4401` | Invalid or revoked key |
| `4403` | Opened from another website |
| `4429` | Too many streams or messages |

## Limits

| | No key | Key |
|---|---|---|
| Requests a minute | 240 | 1,200 |
| Open streams | 10 | 20 |

Over the limit you get `429` with `Retry-After`.

## Keys

`POST /v1/keys` with `{"label": "Office bot"}` returns the key once. Send it as
`Authorization: Bearer idk_...`, not in the URL, where it could end up in logs. `DELETE /v1/keys/current`
revokes the key used for the request and closes its streams.
