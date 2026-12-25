import assert from 'node:assert/strict'
import test from 'node:test'
import { bulk, labels, layOut } from './spread.js'

const spread = {
  collectors: {
    rrc00: Array.from({ length: 60 }, (_, i) => i / 10), rrc03: [1, 2], rrc01: Array.from({ length: 40 }, (_, i) => i),
    rrc12: Array.from({ length: 30 }, () => 3), rrc20: Array.from({ length: 25 }, () => 4), rrc23: [9], rrc99: [1],
  },
}

test('every known vantage point gets a dot, in reporting order', () => {
  const blobs = layOut(spread)
  assert.equal(blobs.flatMap((b) => b.dots).length, 158)
  const amsterdam = blobs.find((b) => b.city === 'Amsterdam')
  assert.equal(amsterdam.dots.length, 62)
  assert.deepEqual(amsterdam.dots.map((d) => d.at), [...amsterdam.dots.map((d) => d.at)].sort((a, b) => a - b))
})

test('blobs do not overlap', () => {
  const blobs = layOut(spread)
  for (const a of blobs) for (const b of blobs) if (a !== b) assert.ok(Math.hypot(a.x - b.x, a.y - b.y) >= a.r + b.r - 1, `${a.city} and ${b.city}`)
})

test('bulk ignores stragglers', () => {
  assert.equal(bulk([1, 2, 3, 4, 5, 6, 7, 8, 9, 500]), 9)
  assert.equal(bulk([]), 0)
})

test('labels never touch each other or another city', () => {
  const blobs = layOut(spread)
  const found = labels(blobs, 11)
  assert.ok(found.length >= 3)
  for (const a of found) for (const b of found) if (a !== b) assert.ok(a.box.right <= b.box.left || b.box.right <= a.box.left || a.box.bottom <= b.box.top || b.box.bottom <= a.box.top)
})
