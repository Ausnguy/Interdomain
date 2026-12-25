import { Link } from 'react-router-dom'
import { count, country, KINDS, localTime, outcome, plural, RPKI, utcDay, utcTime } from '../format.js'
import { useNow } from '../useNow.js'
import { Mark } from './Mark.jsx'

function Agreement({ event }) {
  if (event.kind !== 'visibility_loss') {
    return <span>seen by {count(event.peers)} vantage points</span>
  }
  const share = Math.min(1, event.peers / Math.max(event.peers_usual, 1))
  return (
    <span className="agree">
      <i style={{ '--share': share }} aria-hidden="true" />
      {count(event.peers)} of {count(event.peers_usual)} vantage points
    </span>
  )
}

export function EventRow({ event, isNew }) {
  const now = useNow()
  return (
    <li className="row" data-new={isNew || undefined} data-severity={event.severity}>
      <time dateTime={event.started_at} title={localTime(event.started_at)}>{utcTime(event.started_at)}</time>
      <span className="row-mark"><Mark kind={event.kind} severity={event.severity} label={KINDS[event.kind].name} /></span>
      <div>
        <Link className="row-title" to={`/event/${event.id}`}>{event.summary}</Link>
        <p className="row-facts">
          <span className={event.status === 'open' ? `open ${event.kind}` : undefined}>{outcome(event, now)}</span>
          <Agreement event={event} />
          {event.kind === 'origin_change' && <span>RPKI {RPKI[event.rpki]}</span>}
          {event.network.country && <span>{country(event.network.country)}</span>}
        </p>
      </div>
    </li>
  )
}

/** Small routes flapping in the same minute are one line, not a wall. */
function fold(events) {
  const rows = []
  for (const event of events) {
    const minute = event.started_at.slice(0, 16)
    const last = rows.at(-1)
    const small = event.kind === 'flapping' && event.severity === 'low'
    if (small && last?.minute === minute) last.events.push(event)
    else rows.push({ key: event.id, minute: small ? minute : null, events: [event] })
  }
  return rows
}

function Row({ row, fresh }) {
  const [first] = row.events
  if (row.events.length < 3) return row.events.map((event) => <EventRow key={event.id} event={event} isNew={fresh?.has(event.id)} />)
  return (
    <li className="row">
      <time dateTime={first.started_at}>{utcTime(first.started_at)}</time>
      <span className="row-mark"><Mark kind="flapping" severity="low" label="Flapping" /></span>
      <details>
        <summary className="row-title">{plural(row.events.length, 'network')} started flapping</summary>
        <ul className="plain folded">
          {row.events.map((event) => <li key={event.id}><Link to={`/event/${event.id}`}>{event.summary}</Link></li>)}
        </ul>
      </details>
    </li>
  )
}

export function EventLog({ events, fresh, empty }) {
  if (!events.length) return <div className="empty">{empty}</div>
  const days = []

  for (const event of events) {
    const day = event.started_at.slice(0, 10)
    if (days.at(-1)?.day !== day) days.push({ day, events: [] })
    days.at(-1).events.push(event)
  }

  return days.map(({ day, events: list }) => (
    <section key={day} aria-label={`Events of ${utcDay(day)}`}>
      <h3 className="day">{utcDay(day)}, UTC</h3>
      <ol className="log">
        {fold(list).map((row) => <Row key={row.key} row={row} fresh={fresh} />)}
      </ol>
    </section>
  ))
}
