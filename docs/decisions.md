# Design decisions

Notes on why Interdomain is built the way it is, and what each choice costs.

## Events instead of counts

The first version showed withdrawals per collector. That told you a collector
was busy, but not which network had a problem. The unit is now an event: one
network, a start time, an end time and the peers that saw it. The cost is state.
Something has to remember what was normal in order to notice a change.

## The baseline comes from RIPE

To detect that a route is missing, you have to know it existed. I could have
learned that by watching for days or by loading full table dumps. RIPE also
publishes the RIS whois dump, a 7 MB summary rebuilt every eight hours with every
prefix, its origin AS and how many peers carry it. That gives the "376" in
"350 of 376 peers" right after startup.

The dump can be up to eight hours old, so anything that changed since then looks
new when the detector starts. That's why it stays quiet for the first 15 minutes.

## Store only withdrawn state

The full picture is about 1.5 million prefixes times 350 peers. The detector only
stores which peers have withdrawn a prefix. Healthy routes take no memory beyond
the baseline, and the whole process fits in about 1.3 GB.

The downside is that a silent peer could be fine or gone. When a peer's session
drops, the detector stops counting that peer for any prefix.

## The detector does no I/O

`detector.py` takes messages in and returns events. It reads the time from the
messages instead of the system clock. The same code runs on the live stream, on a
recording at about 20 times real speed, and in unit tests that build a fake outage
in a few lines.

## Prefer missing an event to inventing one

Many of the detector's rules exist because something looked like an outage and
wasn't: our own connection dropping, one router with a wrong clock, a less
specific route still covering the space, RIPE's test beacons. In those cases it
reports nothing, or closes the event as interrupted. People stop reading alerts
that are often wrong.

One bug showed why the reference data has to be fresh. The site marked a route
RPKI invalid while RIPE's own tool said it was valid. Our RPKI copy was an hour
old, and the owner had updated the record just before moving the prefix. RPKI data
is now renewed every ten minutes, within two when an origin looks invalid, and
open events are checked again each time.

## Sequence numbers on the feed

Each change to an event is a row in `event_log` with an increasing `seq`. A client
that disconnects comes back with the last number it handled. The API adds the
client to the live feed first, then sends the backlog and skips duplicates, so
nothing is lost in between. It works like a consumer offset in Kafka.

This is only safe with one writer at a time, so the writer takes an advisory lock.
Delivery is at least once, which means clients should expect the odd duplicate.

## Kafka offsets are stored with the data

The consumer writes its Kafka offset to Postgres in the same transaction as the
rows. After a crash, either both were saved or neither was. There was one gap
left: a commit can succeed while the reply gets lost, and the retry would then
count the batch twice. The consumer now recognises a batch it already wrote.

## One database listener for all clients

One thread holds one Postgres `LISTEN` connection and passes messages to every
client. Each client has a small queue. If it fills up, that client is disconnected
with a close code and can resume from its last `seq`. Unlimited buffering would
let one slow client use up the server's memory.

## Four connections to RIS Live

A single connection fell minutes behind, because one TCP stream over that distance
couldn't keep up. Splitting the collectors over four connections fixed the delay.
My first attempt used threads, which used three times the CPU because of Python's
global interpreter lock, so each connection now has its own process.

## Limited database access for the API

The public API has its own database login. It can read the tables it needs and add
or revoke API keys. If someone took over the API, they still couldn't change
events. Keys are stored as SHA-256 hashes. A slow password hash isn't needed,
because the keys are 256 random bits and can't be guessed.

## Left out

- Hijack labels. Routing data doesn't show intent.
- Route leak detection. It depends on knowing which networks pay which, and
  mistakes in that data cause false alarms.
- User accounts. A key doesn't need an email address, so there's no personal data
  to protect.
- Redis. There is one API process, so in-memory limits are enough. If that
  changes, `limits.py` is the file to replace.
