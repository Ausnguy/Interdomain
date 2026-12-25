const BEFORE = 10
const AFTER = 50
const MINUTE = 60_000

/**
 * Times of an event as fractions of a shared scale that runs from 10 minutes
 * before the start to 50 minutes after it.
 */
export function routeTimes(event, now) {
  const start = Date.parse(event.started_at)
  const at = (time) => ((time - start) / MINUTE + BEFORE) / (BEFORE + AFTER)
  const ended = event.ended_at ? Date.parse(event.ended_at) : null
  const from = at(start)
  // Very short events still need a visible gap.
  const to = Math.max(from + 0.04, at(ended ?? now))
  return {
    from,
    to: Math.min(1, to),
    until: Math.min(1, Math.max(to, at(now))),
    overflows: to > 1,
    recovers: event.status === 'closed' && ['restored', 'reverted', 'settled'].includes(event.outcome) && !(event.kind === 'origin_change' && event.outcome === 'settled'),
    unknown: event.outcome === 'interrupted',
  }
}
