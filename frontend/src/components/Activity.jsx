import { useEffect, useMemo, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { byMinute, niceMax } from '../activity.js'
import { count, KINDS, plural, utcTime } from '../format.js'
import { Mark } from './Mark.jsx'

const MARK_ROW = 18
const PER_COLUMN = 4
const GUTTER = 42 // room for the y axis labels
const compact = new Intl.NumberFormat('en', { notation: 'compact' })

function useWidth(ref) {
  const [width, setWidth] = useState(0)
  useEffect(() => {
    const watcher = new ResizeObserver(([entry]) => setWidth(Math.round(entry.contentRect.width)))
    watcher.observe(ref.current)
    return () => watcher.disconnect()
  }, [ref])
  return width
}

/** Updates per minute for the last hour, with the events that started in each minute below. */
export function Activity({ activity, live, stale, selected, onSelect }) {
  const box = useRef(null)
  const [hover, setHover] = useState(null)
  const width = useWidth(box)
  const small = width > 0 && width < 640
  const columns = small ? 30 : 60
  const height = small ? 110 : 150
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
      : `${utcTime(minute.minute)} UTC: ${count(minute.announcements + minute.withdrawals)} updates, ${count(minute.withdrawals)} of them withdrawals, ${plural(piles[index].length + hidden[index], 'event')}`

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
        <svg width={width} height={height + 20} aria-hidden="true">
          {[0.5, 1].map((share) => (
            <g key={share}>
              <line x1={GUTTER} x2={width} y1={height - share * (height - 16)} y2={height - share * (height - 16)} />
              <text x="0" y={height - share * (height - 16) + 4}>{compact.format(top * share)}</text>
            </g>
          ))}
          {minutes.map((minute, column) => {
            const x = GUTTER + column * step + 1
            const w = Math.max(1, step - 2)
            if (minute.announcements == null) return <rect key={minute.minute} className="no-data" x={x} y={16} width={w} height={height - 16} />
            const unit = (height - 16) / top
            const gone = minute.withdrawals * unit
            const said = minute.announcements * unit
            return (
              <g key={minute.minute} className="bar" data-active={active === column || undefined}>
                <rect className="announced" x={x} y={height - gone - said} width={w} height={said} />
                <rect className="withdrawn" x={x} y={height - gone} width={w} height={gone} />
              </g>
            )
          })}
          <line className="base" x1={GUTTER} x2={width} y1={height} y2={height} />
          {minutes.map((minute, column) => new Date(minute.minute).getUTCMinutes() % 10 === 0 && column > 0 && column < columns - 1 && (
            <text key={minute.minute} x={GUTTER + (column + 0.5) * step} y={height + 15} textAnchor="middle">{utcTime(minute.minute)}</text>
          ))}
        </svg>
      </div>
      <div className="activity-events" style={{ height: depth * MARK_ROW + 4 }}>
        {width > 0 && piles.map((pile, column) => pile.map((event, index) => (
          <Link
            key={event.id}
            to={`/event/${event.id}`}
            className="activity-mark"
            style={{ left: GUTTER + (column + 0.5) * step, top: index * MARK_ROW }}
            title={event.summary}
            tabIndex={-1}
            aria-hidden="true"
            data-passive={small || undefined}
          >
            <Mark kind={event.kind} severity={event.severity} />
          </Link>
        )))}
        {width > 0 && hidden.map((n, column) => n > 0 && (
          <span key={column} className="activity-more" style={{ left: GUTTER + (column + 0.5) * step, top: PER_COLUMN * MARK_ROW }}>{small ? n : `+${n}`}</span>
        ))}
      </div>
      <figcaption>
        <p>{shown ? describe(shown, active) : 'BGP updates per minute. Click a minute to list only the events that started in it.'}</p>
        <ul className="legend">
          <li><i className="key" /> announcements</li>
          <li><i className="key gone" /> withdrawals</li>
          {Object.entries(KINDS).map(([kind, { name }]) => (
            <li key={kind}><Mark kind={kind} severity="medium" /> {name.toLowerCase()}</li>
          ))}
        </ul>
      </figcaption>
    </figure>
  )
}
