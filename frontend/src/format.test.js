import assert from 'node:assert/strict'
import test from 'node:test'
import { directPath, duration, feedQuery, headline, outcome } from './format.js'
import { byMinute, niceMax } from './activity.js'
import { routeTimes } from './routeline.js'

test('durations use at most two units', () => {
  assert.equal(duration(45), '45 s')
  assert.equal(duration(125), '2 min')
  assert.equal(duration(3 * 3600 + 300), '3 h 5 min')
  assert.equal(duration(26 * 3600), '1 d 2 h')
})

test('search recognises addresses and leaves names alone', () => {
  assert.equal(directPath('AS13335'), '/as/13335')
  assert.equal(directPath(' as 13335 '), '/as/13335')
  assert.equal(directPath('1.1.1.1'), '/prefix/1.1.1.1')
  assert.equal(directPath('2606:4700::/32'), '/prefix/2606:4700::/32')
  assert.equal(directPath('99999999999'), null)
  assert.equal(directPath('cafe'), null)
  assert.equal(directPath('level 3'), null)
})

test('filters become a query string, defaults stay out of it', () => {
  assert.equal(feedQuery({ kinds: [], min_severity: 'low' }), '')
  assert.equal(feedQuery({ kinds: ['flapping'], asns: [1, 2], min_severity: 'high' }), '?kind=flapping&asn=1&asn=2&min_severity=high')
})

test('an interrupted event never claims to be restored', () => {
  assert.equal(outcome({ status: 'closed', outcome: 'interrupted', duration_seconds: 60, kind: 'visibility_loss' }), 'end not recorded')
})

test('the y axis ends on a round number above the busiest minute', () => {
  assert.equal(niceMax([{ announcements: 610_000, withdrawals: 20_000 }, { announcements: null, withdrawals: null }]), 1_000_000)
  assert.equal(niceMax([{ announcements: 180_000, withdrawals: 20_000 }]), 200_000)
  assert.equal(niceMax([]), 1000)
})

test('marks that do not fit are counted, not dropped silently', () => {
  const start = Date.parse('2026-01-01T00:00:00Z')
  const events = Array.from({ length: 5 }, (_, i) => ({ id: i, started_at: '2026-01-01T00:01:30Z' }))
  const { piles, hidden } = byMinute(events, start, 3, 3)
  assert.deepEqual(piles[1].map((e) => e.id), [0, 1, 2])
  assert.deepEqual(hidden, [0, 2, 0])
})

test('headlines drop what the status column already says', () => {
  const loss = { summary: 'Acme, Inc. lost all 2 prefixes, now restored.', network: { name: 'Acme, Inc.' } }
  assert.deepEqual(headline(loss), { name: 'Acme, Inc.', rest: ' lost all 2 prefixes', text: 'Acme, Inc. lost all 2 prefixes' })
  const moved = { summary: 'B is announcing 1 prefix normally announced by A. No RPKI record.', network: { name: 'A' }, new_origin: { name: 'B' } }
  assert.equal(headline(moved).text, 'B is announcing 1 prefix normally announced by A')
  assert.equal(headline({ ...moved, summary: moved.summary.replace('No RPKI record.', 'RPKI invalid (wrong origin AS).') }).text, 'B is announcing 1 prefix normally announced by A. RPKI invalid (wrong origin AS)')
})

test('route lines share one scale and stop at now', () => {
  const start = Date.parse('2026-01-01T00:10:00Z')
  const event = { kind: 'visibility_loss', status: 'closed', outcome: 'restored', started_at: '2026-01-01T00:10:00Z', ended_at: '2026-01-01T00:30:00Z' }
  const times = routeTimes(event, start + 40 * 60_000)
  assert.equal(times.from, 10 / 60)
  assert.equal(times.to, 0.5)
  assert.equal(times.until, 50 / 60)
  assert.ok(times.recovers && !times.overflows)
  assert.ok(routeTimes({ ...event, status: 'open', ended_at: null, outcome: null }, start + 3 * 3_600_000).overflows)
})
