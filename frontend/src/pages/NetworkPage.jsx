import { useState } from 'react'
import { Link, useOutletContext, useParams } from 'react-router-dom'
import { useApi } from '../api.js'
import { Code, Loading, Problem } from '../components/Bits.jsx'
import { EventLog } from '../components/EventLog.jsx'
import { count, country, duration, plural, since, utcDay } from '../format.js'
import { pin, usePinned } from '../pinned.js'
import { useNow } from '../useNow.js'
import { useTitle } from '../useTitle.js'

function Month({ days, since: began }) {
  const byDate = new Map(days.map((d) => [d.date, d]))
  const today = useNow()
  const cells = Array.from({ length: 30 }, (_, index) => {
    const date = new Date(today - (29 - index) * 86_400_000).toISOString().slice(0, 10)
    return { date, ...byDate.get(date) }
  })
  const total = days.reduce((sum, day) => sum + day.events, 0)

  return (
    <figure className="month">
      <div aria-hidden="true">
        {cells.map((cell) => <i key={cell.date} data-severity={cell.severity} data-unknown={(began && cell.date < began.slice(0, 10)) || undefined} title={`${utcDay(cell.date)}: ${plural(cell.events ?? 0, 'event')}`} />)}
      </div>
      <figcaption>{plural(total, 'event')} on {plural(days.length, 'day')} of the last 30.{began && today - Date.parse(began) < 30 * 86_400_000 ? ` We have been watching ${since(began)}.` : ''}</figcaption>
    </figure>
  )
}

export function NetworkPage() {
  const { asn } = useParams()
  const now = useNow()
  const number = /^\d{1,10}$/.test(asn) ? Number(asn) : null
  const { data: network, error, reload } = useApi(number == null ? null : `/v1/networks/${number}`)
  const log = useApi(number == null ? null : `/v1/events?asn=${number}&limit=50`, 20_000)
  const pinned = usePinned()
  const { data: status } = useOutletContext()
  const [all, setAll] = useState(false)
  useTitle(network?.name ?? `AS${asn}`)

  if (number == null || (error && error.status === 404)) {
    return (
      <div className="page prose">
        <h1>We don't know AS{asn}.</h1>
        <p>It may be private, unassigned, or newer than RIPE's list of names. <Link to="/">Back to the live page</Link>.</p>
      </div>
    )
  }
  if (error && !network) return <div className="page"><Problem error={error} retry={reload} /></div>
  if (!network) return <div className="page"><Loading what="Looking it up" /></div>

  const open = log.data?.events.filter((event) => event.status === 'open' && event.kind !== 'origin_change') ?? []
  const last = log.data?.events[0]
  const most = Math.max(1, ...network.prefixes.map((p) => p.peers_usual))
  const isPinned = pinned?.asn === number

  const quiet = log.data && !log.data.events.length

  const prefixes = (
    <section>
      <h2>{plural(network.prefix_count, 'prefix', 'prefixes')} it normally announces</h2>
      <p>The bar is how many of RIPE's vantage points carry each one.</p>
      <ul className="carried">
        {network.prefixes.slice(0, all ? undefined : 24).map(({ prefix, peers_usual }) => (
          <li key={prefix}>
            <Link className="code" to={`/prefix/${prefix}`}>{prefix}</Link>
            <i style={{ '--share': peers_usual / most }} aria-hidden="true" />
            <span>{count(peers_usual)}</span>
          </li>
        ))}
      </ul>
      {!all && network.prefixes.length > 24 && <button type="button" className="quiet" onClick={() => setAll(true)}>Show {network.prefix_count > 200 ? 'the first 200' : `all ${network.prefixes.length}`}</button>}
    </section>
  )

  return (
    <div className="page">
      <div className="head">
        <p className="kind"><span><span className="code">AS{number}</span>{network.country && `, registered in ${country(network.country)}`}</span></p>
        <h1>{network.name}</h1>
        <p className="lead">
          {!log.data ? 'Checking its routes.' : open.length ? open[0].summary : last ? `No open events. The last one was ${duration((now - Date.parse(last.started_at)) / 1000)} ago.` : `We have recorded nothing about it ${since(status?.recording_since)}.`}
        </p>
        <p><button type="button" onClick={() => pin(isPinned ? null : network)} aria-pressed={isPinned}>{isPinned ? 'Unpin from the live page' : 'Pin to the live page'}</button></p>
      </div>
      {network.days.length > 0 && <Month days={network.days} since={status?.recording_since} />}
      <div className="split">
        <div>
          {!quiet && (
            <section>
              <h2>Its events</h2>
              {log.data ? <EventLog events={log.data.events} /> : log.error ? <Problem error={log.error} retry={log.reload} /> : <Loading what="Fetching events" />}
            </section>
          )}
          {prefixes}
        </div>
        <aside>
          <section className="card">
            <h2>Get told when it breaks</h2>
            <p>Only this network, straight to your terminal or your code.</p>
            <Code label="Command to follow this network">{`curl -N "${location.origin}/v1/sse?asn=${number}&last=5"`}</Code>
          </section>
        </aside>
      </div>
    </div>
  )
}
