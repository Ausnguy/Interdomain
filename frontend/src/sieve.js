// The arithmetic behind the sieve, kept apart from the drawing.

const SCALES = [100, 200, 500, 1000, 2000, 5000, 10000, 20000, 50000]

/** Updates per grain: the smallest round number that lets the tallest
 *  ordinary minute fit. One freak minute may overflow; it is marked as such. */
export function grainScale(minutes, capacity) {
  const totals = minutes.map((m) => m.announcements + m.withdrawals).filter((n) => n > 0).sort((a, b) => a - b)
  if (!totals.length) return SCALES[3]
  const tall = totals[Math.min(totals.length - 1, Math.floor(totals.length * 0.85))]
  return SCALES.find((scale) => tall / scale <= capacity) ?? SCALES.at(-1)
}

/** A stable pseudo-random number in 0..1 for a grain, so sand never jumps. */
export function jitter(a, b) {
  const x = Math.sin(a * 127.1 + b * 311.7) * 43758.5453
  return x - Math.floor(x)
}

/** Which grains of a column are withdrawals: spread evenly, exact in number. */
export function isWithdrawal(index, total, withdrawals) {
  if (!withdrawals) return false
  return Math.floor(((index + 1) * withdrawals) / total) > Math.floor((index * withdrawals) / total)
}

/** Stack marks below the line: worst first, then as many as fit. */
export function hang(events, start, columns, perColumn) {
  const piles = Array.from({ length: columns }, () => [])
  const hidden = Array(columns).fill(0)
  for (const event of events) {
    const column = Math.floor((Date.parse(event.started_at) - start) / 60000)
    if (column < 0 || column >= columns) continue
    if (piles[column].length < perColumn) piles[column].push(event)
    else hidden[column] += 1
  }
  return { piles, hidden }
}
