import { CITIES, COLLECTORS } from './world.js'

const GAP = 8.1
const TURN = Math.PI * (3 - Math.sqrt(5))

/**
 * Lay an event's vantage points out on the map: one blob of dots per city,
 * pushed apart where cities are closer than their blobs are wide. Dots fill
 * from the middle in the order they reported.
 */
export function layOut(spread) {
  const cities = new Map()

  for (const [collector, times] of Object.entries(spread.collectors)) {
    const city = COLLECTORS[collector]
    if (!city) continue
    if (!cities.has(city)) cities.set(city, [])
    cities.get(city).push(...times)
  }

  const blobs = [...cities].map(([city, times]) => {
    const [x, y] = CITIES[city]
    return { city, home: { x, y }, x, y, r: GAP * 0.56 * Math.sqrt(times.length) + 4, times: times.sort((a, b) => a - b) }
  })

  for (let round = 0; round < 400; round++) {
    for (const blob of blobs) {
      blob.x += (blob.home.x - blob.x) * 0.02
      blob.y += (blob.home.y - blob.y) * 0.02
    }
    for (let i = 0; i < blobs.length; i++) {
      for (let j = i + 1; j < blobs.length; j++) separate(blobs[i], blobs[j])
    }
  }

  // The pull home may have reopened small overlaps. Settle them for good.
  for (let round = 0; round < 60; round++) {
    for (let i = 0; i < blobs.length; i++) {
      for (let j = i + 1; j < blobs.length; j++) separate(blobs[i], blobs[j])
    }
  }

  return blobs.map((blob) => ({
    ...blob,
    dots: blob.times.map((at, index) => ({
      at,
      x: blob.x + GAP * 0.56 * Math.sqrt(index + 0.5) * Math.cos(index * TURN),
      y: blob.y + GAP * 0.56 * Math.sqrt(index + 0.5) * Math.sin(index * TURN),
    })),
  }))
}

function separate(a, b) {
  const dx = b.x - a.x || 0.01
  const dy = b.y - a.y || 0.01
  const distance = Math.hypot(dx, dy)
  const overlap = a.r + b.r + 3 - distance
  if (overlap <= 0) return
  // The smaller blob gives way more.
  const share = b.r ** 2 / (a.r ** 2 + b.r ** 2)
  a.x -= (dx / distance) * overlap * share
  a.y -= (dy / distance) * overlap * share
  b.x += (dx / distance) * overlap * (1 - share)
  b.y += (dy / distance) * overlap * (1 - share)
}

/** When the last few stragglers are ignored, how long did it take? */
export function bulk(times, share = 0.9) {
  const sorted = [...times].sort((a, b) => a - b)
  return sorted[Math.max(0, Math.ceil(sorted.length * share) - 1)] ?? 0
}
