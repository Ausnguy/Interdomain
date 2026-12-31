import { Link } from 'react-router-dom'
import { count, country, headline, KINDS, localTime, outcome, plural, utcDay, utcTime } from '../format.js'
import { useNow } from '../useNow.js'
import { RouteLine } from './RouteLine.jsx'

export function EventRow({ event, isNew, hideCountry }) {
  const now = useNow()
  const { name, rest } = headline(event)
  return (
    <li className="row" data-new={isNew || undefined} data-severity={event.severity}>
      <time dateTime={event.started_at} title={localTime(event.started_at)}>{utcTime(event.started_at)}</time>
      <span className="row-line" title={KINDS[event.kind].name}><span className="sr">{KINDS[event.kind].name}</span><RouteLine event={event} /></span>
      <Link className="row-title" to={`/event/${event.id}`}><strong>{name}</strong>{rest}</Link>
      {!hideCountry && <span className="row-country">{country(event.network.country)}</span>}
      <span className="row-peers">{count(event.peers)}{event.kind === 'visibility_loss' && ` of ${count(Math.max(event.peers, event.peers_usual))}`}<span className="narrow"> peers</span></span>
      <span className={event.status === 'open' ? 'row-status open' : 'row-status'} data-unknown={event.outcome === 'interrupted' || undefined} title={event.outcome === 'interrupted' ? 'The detector restarted while this event was open' : undefined}>{outcome(event, now)}</span>
    </li>
  )
}

/** Low-severity flapping in the same minute is collapsed into one row. */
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

function Row({ row, fresh, hideCountry }) {
  const [first] = row.events
  if (row.events.length < 3) return row.events.map((event) => <EventRow key={event.id} event={event} isNew={fresh?.has(event.id)} hideCountry={hideCountry} />)
  return (
    <li className="row">
      <time dateTime={first.started_at}>{utcTime(first.started_at)}</time>
      <span className="row-line"><RouteLine event={first} /></span>
      <details>
        <summary className="row-title">{plural(row.events.length, 'network')} started flapping</summary>
        <ul className="plain folded">
          {row.events.map((event) => <li key={event.id}><Link to={`/event/${event.id}`}>{headline(event).text}</Link></li>)}
        </ul>
      </details>
    </li>
  )
}

export function EventLog({ events, fresh, empty, hideCountry }) {
  if (!events.length) return <div className="empty">{empty}</div>
  const days = []

  for (const event of events) {
    const day = event.started_at.slice(0, 10)
    if (days.at(-1)?.day !== day) days.push({ day, events: [] })
    days.at(-1).events.push(event)
  }

  return days.map(({ day, events: list }) => (
    <section key={day} aria-label={`Events of ${utcDay(day)}`}>
      <h3 className="day">{utcDay(day)}</h3>
      <div className="row row-head" data-no-country={hideCountry || undefined} aria-hidden="true"><span>UTC</span><span>Route</span><span>Event</span>{!hideCountry && <span className="row-country">Country</span>}<span className="row-peers">Peers</span><span className="row-status">Status</span></div>
      <ol className="log" data-no-country={hideCountry || undefined}>
        {fold(list).map((row) => <Row key={row.key} row={row} fresh={fresh} hideCountry={hideCountry} />)}
      </ol>
    </section>
  ))
}
