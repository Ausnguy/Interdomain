import { useEffect, useMemo, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { byMinute, niceMax } from '../activity.js'
import { count, plural, utcTime } from '../format.js'

const MARK_ROW = 16
const PER_COLUMN = 4
const GUTTER = 62 // room for the row labels

function useWidth(ref) {
  const [width, setWidth] = useState(0)
  useEffect(() => {
    const watcher = new ResizeObserver(([entry]) => setWidth(Math.round(entry.contentRect.width)))
    watcher.observe(ref.current)
    return () => watcher.disconnect()
  }, [ref])
  return width
}

/** Events that started in each minute of the last hour, above the number of updates per minute. */
export function Activity({ activity, live, stale, selected, onSelect }) {
  const box = useRef(null)
  const [hover, setHover] = useState(null)
  const width = useWidth(box)
  const small = width > 0 && width < 640
  const columns = small ? 30 : 60
  const height = small ? 56 : 64
  const step = (width - GUTTER) / columns

  const minutes = useMemo(() => {
    const shown = activity.minutes.slice(-columns)
    // The current minute is still filling up, so the live count can be ahead of the stored one.
    return shown.map((m) => (live && Date.parse(m.minute) === live.minute ? {
      ...m,
      announcements: Math.max(m.announcements ?? 0, live.announcements),
      withdrawals: Math.max(m.withdrawals ?? 0, live.withdrawals),
    } : m))
  }, [activity, columns, live])

  const top = niceMax(minutes)
  const start = Date.parse(minutes[0]?.minute)
  const { piles, hidden } = useMemo(() => byMinute(activity.events, start, columns, PER_COLUMN), [activity.events, start, columns])
  const depth = Math.max(1, ...piles.map((pile, i) => pile.length + (hidden[i] ? 1 : 0)))
  const active = hover ?? (selected == null ? null : minutes.findIndex((m) => m.minute === selected))
  const shown = active != null && active >= 0 ? minutes[active] : null

  const columnAt = (event) => Math.max(0, Math.min(columns - 1, Math.floor((event.clientX - box.current.getBoundingClientRect().left - GUTTER) / step)))

  const keys = (event) => {
    const from = active != null && active >= 0 ? active : columns - 1
    const to = { ArrowLeft: from - 1, ArrowRight: from + 1, Home: 0, End: columns - 1 }[event.key]
    if (to != null) {
      event.preventDefault()
      onSelect(minutes[Math.max(0, Math.min(columns - 1, to))].minute)
    } else if (event.key === 'Escape') onSelect(null)
  }

  const describe = (minute, index) =>
    minute.announcements == null
      ? `${utcTime(minute.minute)} UTC: no data`
      : `${utcTime(minute.minute)} UTC: ${count(minute.announcements + minute.withdrawals)} updates, ${plural(piles[index].length + hidden[index], 'event')}`

  const lane = depth * MARK_ROW + 6

  return (
    <figure className="activity" data-stale={stale || undefined}>
      <div
        ref={box}
        className="activity-box"
        role="slider"
        tabIndex={0}
        aria-label="Pick a minute of the last hour"
        aria-valuemin={0}
        aria-valuemax={columns - 1}
        aria-valuenow={active != null && active >= 0 ? active : columns - 1}
        aria-valuetext={shown ? describe(shown, active) : 'No minute picked'}
        onPointerMove={(event) => event.pointerType === 'mouse' && setHover(columnAt(event))}
        onPointerLeave={() => setHover(null)}
        onClick={(event) => {
          const minute = minutes[columnAt(event)]?.minute
          onSelect(minute === selected ? null : minute)
        }}
        onKeyDown={keys}
      >
        <svg width={width} height={lane + height + 22} aria-hidden="true">
          <text x="0" y={lane - 8}>Events</text>
          <text x="0" y={lane + height}>Updates</text>
          {active != null && active >= 0 && <rect className="picked" x={GUTTER + active * step} y="0" width={step} height={lane + height} />}
          <g transform={`translate(0 ${lane})`}>
            <line x1={GUTTER} x2={width} y1="0" y2="0" />
            {minutes.map((minute, column) => {
              const x = GUTTER + column * step + 1
              const w = Math.max(1, step - 2)
              if (minute.announcements == null) return <rect key={minute.minute} className="no-data" x={x} y="4" width={w} height={height - 4} />
              const tall = ((minute.announcements + minute.withdrawals) / top) * (height - 8)
              return <rect key={minute.minute} className="bar" data-now={column === columns - 1 || undefined} x={x} y={height - tall} width={w} height={tall} />
            })}
            <line className="base" x1={GUTTER} x2={width} y1={height} y2={height} />
            {minutes.map((minute, column) => new Date(minute.minute).getUTCMinutes() % 10 === 0 && column > 0 && column < columns - 3 && (
              <text key={minute.minute} x={GUTTER + (column + 0.5) * step} y={height + 16} textAnchor="middle">{utcTime(minute.minute)}</text>
            ))}
            <text x={width} y={height + 16} textAnchor="end">now</text>
          </g>
        </svg>
        {width > 0 && piles.map((pile, column) => pile.map((event, index) => (
          <Link
            key={event.id}
            to={`/event/${event.id}`}
            className="activity-mark"
            data-severity={event.severity}
            style={{ left: GUTTER + (column + 0.5) * step, top: lane - 6 - (index + 1) * MARK_ROW }}
            title={event.summary}
            tabIndex={-1}
            aria-hidden="true"
            data-passive={small || undefined}
            onClick={(click) => click.stopPropagation()}
          />
        )))}
        {width > 0 && hidden.map((n, column) => n > 0 && (
          <span key={column} className="activity-more" style={{ left: GUTTER + (column + 0.5) * step, top: lane - 6 - (PER_COLUMN + 1) * MARK_ROW }}>{small ? n : `+${n}`}</span>
        ))}
      </div>
      <figcaption>{shown ? describe(shown, active) : `Each dot is an event, larger if more severe. ${small ? 'Tap' : 'Click'} a minute to list only what started then.`}</figcaption>
    </figure>
  )
}
