import { Link, useParams } from 'react-router-dom'
import { useApi } from '../api.js'
import { Code, Loading, Problem } from '../components/Bits.jsx'
import { EventLog } from '../components/EventLog.jsx'
import { count, country, duration, plural, utcDay } from '../format.js'
import { pin, usePinned } from '../pinned.js'
import { useNow } from '../useNow.js'
import { useTitle } from '../useTitle.js'

function Month({ days }) {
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
        {cells.map((cell) => <i key={cell.date} data-severity={cell.severity} title={`${utcDay(cell.date)}: ${plural(cell.events ?? 0, 'event')}`} />)}
      </div>
      <figcaption>{total ? `${plural(total, 'event')} on ${plural(days.length, 'day')} of the last 30.` : 'No events in the last 30 days, or in as many of them as we were running.'}</figcaption>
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
  const isPinned = pinned?.asn === number

  return (
    <div className="page">
      <div className="head">
        <p className="kind"><span className="code">AS{number}</span>{network.country && `, registered in ${country(network.country)}`}</p>
        <h1>{network.name}</h1>
        <p className="lead">
          {!log.data ? 'Checking its routes.' : open.length ? open[0].summary : last ? `Its routes look normal from here. Last event ${duration((now - Date.parse(last.started_at)) / 1000)} ago.` : 'Its routes look normal from here. We have never had to write anything about it.'}
        </p>
        <p><button type="button" onClick={() => pin(isPinned ? null : network)} aria-pressed={isPinned}>{isPinned ? 'Unpin from the live page' : 'Pin to the live page'}</button></p>
      </div>
      <Month days={network.days} />
      <div className="split">
        <section>
          <h2>Its events</h2>
          {log.data ? <EventLog events={log.data.events} empty={<p>None. Boring is good here.</p>} /> : log.error ? <Problem error={log.error} retry={log.reload} /> : <Loading what="Fetching events" />}
        </section>
        <aside>
          <section className="card">
            <h2>Get told when it breaks</h2>
            <p>Only this network, straight to your terminal or your code.</p>
            <Code label="Command to follow this network">{`curl -N "${location.origin}/v1/sse?asn=${number}&last=5"`}</Code>
          </section>
          <section className="card">
            <h2>{plural(network.prefix_count, 'prefix', 'prefixes')}</h2>
            <p>What it normally announces, and how many vantage points carry each.</p>
            <ul className="prefixes counted">
              {network.prefixes.map(({ prefix, peers_usual }) => <li key={prefix}><Link className="code" to={`/prefix/${prefix}`}>{prefix}</Link><span>{count(peers_usual)}</span></li>)}
            </ul>
            {network.prefixes.length === 200 && <p>The first 200.</p>}
          </section>
        </aside>
      </div>
    </div>
  )
}
