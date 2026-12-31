import { CITIES, COLLECTORS } from './world.js'

const GAP = 6.6
const TURN = Math.PI * (3 - Math.sqrt(5))

/**
 * Lay an event's peers out on the map: one blob of dots per city,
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

  // Moving blobs towards home can reopen small overlaps, so separate once more.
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
  // Move the smaller blob further.
  const share = b.r ** 2 / (a.r ** 2 + b.r ** 2)
  a.x -= (dx / distance) * overlap * share
  a.y -= (dy / distance) * overlap * share
  b.x += (dx / distance) * overlap * (1 - share)
  b.y += (dy / distance) * overlap * (1 - share)
}

/** City names and peer counts, placed below, above or beside each blob where they fit. */
export function labels(blobs, size) {
  const placed = []
  for (const blob of [...blobs].sort((a, b) => b.times.length - a.times.length)) {
    const text = `${blob.city} ${blob.times.length}`
    const wide = text.length * size * 0.56
    const side = blob.r + 4
    const spots = [
      { x: blob.x, y: blob.y + blob.r + size, anchor: 'middle', left: blob.x - wide / 2 },
      { x: blob.x, y: blob.y - blob.r - 4, anchor: 'middle', left: blob.x - wide / 2 },
      { x: blob.x - side, y: blob.y + size * 0.35, anchor: 'end', left: blob.x - side - wide },
      { x: blob.x + side, y: blob.y + size * 0.35, anchor: 'start', left: blob.x + side },
    ]
    for (const { left, ...spot } of spots) {
      const box = { left, right: left + wide, top: spot.y - size * 0.8, bottom: spot.y + size * 0.25 }
      const hits = (b) => box.left < b.right && box.right > b.left && box.top < b.bottom && box.bottom > b.top
      const onBlob = blobs.some((b) => b !== blob && hits({ left: b.x - b.r + 2, right: b.x + b.r - 2, top: b.y - b.r + 2, bottom: b.y + b.r - 2 }))
      if (onBlob || placed.some((p) => hits(p.box))) continue
      placed.push({ city: blob.city, text, ...spot, box })
      break
    }
  }
  return placed
}

/** Time by which `share` of the peers had reported. */
export function bulk(times, share = 0.9) {
  const sorted = [...times].sort((a, b) => a - b)
  return sorted[Math.max(0, Math.ceil(sorted.length * share) - 1)] ?? 0
}
