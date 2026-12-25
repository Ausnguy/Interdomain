# Putting it on the internet

The compose file is safe to run on a laptop because nothing listens outside
`127.0.0.1`. Publishing it takes a few decisions first.

## Before anything else

1. **Ask the RIPE NCC.** Their [terms](https://www.ripe.net/about-us/legal/terms-of-service)
   restrict redistributing their data, and the [RIS page](https://ripe.net/analyse/internet-measurements/routing-information-service-ris/commercial-use)
   doesn't clearly cover a free public service built on it. This site publishes
   derived events, not the raw feed, but the question is theirs to answer.
2. Set `client=` in `RIPE_WS_URL` to something that identifies your site.

## The machine

One VM: 4 cores, 12 GB of memory, 100 GB of disk. Kafka is capped at 20 GB and
raw rows at about three hours.

## The steps

1. Fill `.env`: both passwords, and `SITE_ORIGINS=https://your.domain`.
2. Put a TLS proxy or tunnel in front of port 8080. No inbound port of the VM
   should be open. With Cloudflare Tunnel, run `cloudflared` on the same host,
   pointed at `http://127.0.0.1:8080`.
3. Set `TRUSTED_PROXY` to the address nginx sees that proxy connect from (for a
   proxy on the host, that is the gateway of the compose network `outside`:
   `docker network inspect <project>_outside`). Get this wrong and every visitor
   shares one rate limit. Check: `/v1/me/network` should name your own network.
4. `docker compose --profile app up -d --build`, and wait for `/readyz`.

## Afterwards

- Watch `/v1/status` from outside. Alert when `state` isn't `live`.
- Back up what can't be rebuilt: `pg_dump -t api_keys -t events -t event_log`.
- To slow down key creation further, set `TURNSTILE_SECRET` and add the widget.
- Upgrades: `git pull`, then the same `up` command. The detector restarts, so
  open events are closed as `interrupted` and it is quiet for 15 minutes.
