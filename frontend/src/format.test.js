import assert from 'node:assert/strict'
import test from 'node:test'
import { directPath, duration, feedQuery, outcome } from './format.js'
import { grainScale, hang, isWithdrawal } from './sieve.js'

test('durations read like a person would say them', () => {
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
  assert.equal(outcome({ status: 'closed', outcome: 'interrupted', duration_seconds: 60, kind: 'visibility_loss' }), 'we lost track')
})

test('the grain scale fits the window and ignores one freak minute', () => {
  const minutes = Array.from({ length: 60 }, () => ({ announcements: 500_000, withdrawals: 20_000 }))
  minutes[10].announcements = 40_000_000
  assert.equal(grainScale(minutes, 300), 2000)
  assert.equal(grainScale([], 300), 1000)
})

test('withdrawal grains are exact in number', () => {
  for (const [total, gone] of [[300, 21], [7, 7], [100, 0], [13, 5]]) {
    let n = 0
    for (let i = 0; i < total; i++) n += isWithdrawal(i, total, gone)
    assert.equal(n, gone)
  }
})

test('marks that do not fit are counted, not dropped silently', () => {
  const start = Date.parse('2026-01-01T00:00:00Z')
  const events = Array.from({ length: 5 }, (_, i) => ({ id: i, started_at: '2026-01-01T00:01:30Z' }))
  const { piles, hidden } = hang(events, start, 3, 3)
  assert.deepEqual(piles[1].map((e) => e.id), [0, 1, 2])
  assert.deepEqual(hidden, [0, 2, 0])
})
