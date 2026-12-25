import { duration } from '../format.js'
import { routeTimes } from '../routeline.js'
import { useNow } from '../useNow.js'

function Line({ kind, times, width, height }) {
  const pad = 2
  const x = (share) => pad + share * (width - 2 * pad)
  const { from, to, until, overflows, recovers, unknown } = times
  const split = kind === 'origin_change'
  const high = split ? height * 0.25 : height / 2
  const low = height * 0.75
  const bend = Math.min(6, (x(to) - x(from)) / 2)
  const edge = overflows && !recovers ? x(1) - 5 : x(to)
  const y = split ? low : high

  return (
    <>
      <path className="line-was" d={`M${x(0)} ${high}H${x(from)}`} />
      {kind === 'visibility_loss' && <path className="line-gone" d={`M${x(from)} ${high}H${edge}`} />}
      {kind === 'flapping' && <path className="line-was line-flap" d={`M${x(from) + 3} ${high}H${edge}`} />}
      {split && (
        <>
          <path className="line-gone" d={`M${x(from)} ${high}H${edge}`} />
          <path className="line-was" d={`M${x(from)} ${high}L${x(from) + bend} ${low}H${recovers ? x(to) - bend : edge}${recovers ? `L${x(to)} ${high}` : ''}`} />
        </>
      )}
      {recovers && until > to && <path className="line-was" d={`M${x(to)} ${high}H${x(until)}`} />}
      {unknown && until > to && <path className="line-unknown" d={`M${x(to) + 3} ${y}H${x(until)}`} />}
      {overflows && !recovers && <path className="line-more" d={`M${x(1) - 4} ${y - 3}l3.5 3l-3.5 3`} />}
    </>
  )
}

/** What happened to the route: solid while it was up, a gap while it was gone. */
export function RouteLine({ event, width = 96, height = 16 }) {
  const now = useNow()
  const lasted = duration((event.ended_at ? Date.parse(event.ended_at) - Date.parse(event.started_at) : now - Date.parse(event.started_at)) / 1000)
  return (
    <svg className="route-line" viewBox={`0 0 ${width} ${height}`} width={width} height={height} aria-hidden="true">
      <title>{lasted}</title>
      <Line kind={event.kind} times={routeTimes(event, now)} width={width} height={height} />
    </svg>
  )
}

const SAMPLE = { from: 0.32, to: 0.68, until: 1, overflows: false, recovers: true, unknown: false }

/** The same drawing as a symbol for a kind of event. */
export function KindLine({ kind, width = 30, height = 14 }) {
  return (
    <svg className="route-line" viewBox={`0 0 ${width} ${height}`} width={width} height={height} aria-hidden="true">
      <Line kind={kind} times={SAMPLE} width={width} height={height} />
    </svg>
  )
}
