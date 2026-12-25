# Deployment

By default everything listens on `127.0.0.1` only. These are the steps to make the
site public.

## Before you start

1. Ask the RIPE NCC for permission. Their [terms](https://www.ripe.net/about-us/legal/terms-of-service)
   restrict redistributing their data, and the [RIS page](https://ripe.net/analyse/internet-measurements/routing-information-service-ris/commercial-use)
   doesn't clearly cover a free public service built on it. The site
   publishes derived events and no raw data, but they should confirm that's allowed.
2. Set `client=` in `RIPE_WS_URL` to something that identifies your site.

## Server

One VM with 4 cores, 12 GB of memory, 100 GB of disk. Kafka is capped at 20 GB and
raw rows at about three hours.

## Steps

1. Fill `.env`: both passwords, and `SITE_ORIGINS=https://your.domain`.
2. Put a TLS proxy or tunnel in front of port 8080. No inbound port of the VM
   should be open. With Cloudflare Tunnel, run `cloudflared` on the same host,
   pointed at `http://127.0.0.1:8080`.
3. Set `TRUSTED_PROXY` to the address nginx sees that proxy connect from (for a
   proxy on the host, that is the gateway of the compose network `outside`:
   `docker network inspect <project>_outside`). If it's wrong, all visitors
   share one rate limit. To check, open `/v1/me/network`. It should show your own
   network. `null` means the setting is wrong.
4. `docker compose --profile app up -d --build`, and wait for `/readyz`.

## Maintenance

- Watch `/v1/status` from outside. Alert when `state` isn't `live`.
- Back up keys and events: `pg_dump -t api_keys -t events -t event_log`.
- Upgrades: `git pull`, then the same `up` command. This restarts
  the detector, which closes open events as `interrupted` and reports nothing for
  15 minutes.
