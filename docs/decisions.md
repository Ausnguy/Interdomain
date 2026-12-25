# The decisions, and how to explain them

Each one: what the idea is, why it is here, what it costs, and a sentence for
when somebody asks.

## 1. Events instead of counts

**The idea.** The first version counted withdrawals per collector. A count says
something is noisy; it can't say what broke or for whom. Now the unit is an
*event*: one network, a start, an end, evidence.

**The cost.** An event needs state: something has to remember what was normal.

**Say it:** "I was showing metrics where users needed answers, so I moved from
aggregating the stream to detecting events in it."

## 2. A baseline from outside, not learned

**The idea.** To know a route is *missing* you must know it was *there*. You can
learn that by watching for days, or load a full table dump. RIPE publishes a
third thing: a small summary, rebuilt every eight hours, of every prefix, who announces it and how many
of their peers carry it. It is 7 MB, and it is the denominator in "350 of 376".

**The cost.** It can be eight hours old, so anything that changed since then
looks new after a start. That is what the 15 quiet minutes are for.

**Say it:** "The cold-start problem went away when I found reference data that
already had the answer, instead of building state for a week."

## 3. Keep only what is broken

**The idea.** The full picture is about 1.5 million prefixes times 350 peers.
The detector stores just the peers that have *withdrawn* a prefix. Healthy routes
cost nothing, so memory follows the damage.

**The cost.** Silence is ambiguous: a peer that says nothing may be fine or may
be gone. So a lost session removes a peer's vote rather than counting for or
against.

**Say it:** "I store the exceptions, not the state of the world. That is the
difference between 1.3 GB and something that needs a cluster."

## 4. A pure detector

**The idea.** `detector.py` does no input or output and takes its clock from the
messages. The same code runs live, over a recording at about 20 times real speed, and
in tests that build a fake outage in a few lines.

**Say it:** "Time is an input. That made a streaming algorithm testable like a
function."

## 5. Being wrong in the safe direction

Most of the detector's rules exist because something looked like an outage and
wasn't: our own connection dropping, one router's clock being wrong, a broader
route still covering the space, RIPE's test beacons. In each case it prefers to
say nothing, or "we lost track", over inventing an outage.

**Say it:** "For an alerting system, precision buys trust. I would rather miss
one than make people ignore the next."

The best example came from checking one alert by hand. The site said RPKI forbade
a route. RIPE said RPKI allowed it. Both were right, an hour apart: the owner had
updated the record and then moved the prefix. The fix was not a threshold but
freshness, plus judging open events again when new data arrives.

## 6. A log with sequence numbers

**The idea.** Every change to an event is a row in `event_log` with an increasing
number. A client that drops off reconnects with the last number it saw. The API
adds the client to the live feed *before* reading the backlog and skips what it
has already sent, so nothing falls between the two.

**What it is.** A small version of what Kafka does with offsets.

**The cost.** Order is only safe with one writer at a time, hence the advisory
lock. Delivery is at least once: a client may see something twice, never miss it.

**Say it:** "Resumable delivery is just an ordered log plus a cursor the client
owns."

## 7. Offsets in the same transaction as the data

The consumer saves its Kafka position in Postgres together with the rows. If it
crashes, both happened or neither did. One gap was left: a commit that succeeds
while the reply gets lost, followed by a retry. It now recognises its own batch.

**Say it:** "Exactly-once processing here is at-least-once delivery plus an
idempotent write."

## 8. One listener, many clients

One thread holds one `LISTEN` connection. Each client has a small queue. A client
that can't keep up is disconnected with a code that says so. Buffering for it
instead would let the slowest reader use up everybody's memory.

**Say it:** "Backpressure is a decision about who suffers. I chose the slow
client, and gave it a way to catch up."

## 9. Four connections to RIS Live

One connection fell minutes behind: a single TCP stream over a long distance has
a ceiling. Splitting by collector fixed the delay. Threads then burned three times
the CPU waiting on Python's global lock, so each connection is a process.

**Say it:** "I measured first. The bottleneck was the network path, then the
GIL, and they needed different fixes."

## 10. Least privilege

The public API has its own database login, which can read a few tables and add an
API key. If the API were taken over, it still couldn't change an event. Keys are
stored as hashes. A plain SHA-256 is right here, because the keys are 256 random
bits; slow hashes are for passwords people make up.

**Say it:** "I assumed the API gets compromised, and asked what that person could
do next."

## 11. What was left out, on purpose

- **Calling anything a hijack.** Routes don't show intent.
- **Route-leak detection.** It needs to know who pays whom. Small errors in that
  data cause false alarms.
- **Accounts.** A key needs no email, so there is no personal data to lose.
- **Redis.** One API process doesn't need it. `limits.py` is where it would go.
