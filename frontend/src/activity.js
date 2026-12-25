const STEPS = [1, 2, 2.5, 5, 10]

/** Top of the y axis: the next round number above the busiest minute. */
export function niceMax(minutes) {
  const top = Math.max(1000, ...minutes.map((m) => (m.announcements ?? 0) + (m.withdrawals ?? 0)))
  const size = 10 ** Math.floor(Math.log10(top))
  return STEPS.map((step) => step * size).find((value) => value >= top)
}

/** Events per minute column, worst first, and how many didn't fit. */
export function byMinute(events, start, columns, perColumn) {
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
