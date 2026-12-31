import { Fragment, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { useApi } from '../api.js'
import { Copy, Loading, NetworkLink, Problem } from '../components/Bits.jsx'
import { RouteLine } from '../components/RouteLine.jsx'
import { Spread } from '../components/Spread.jsx'
import { count, duration, headline, KINDS, localTime, outcome, RPKI, utcDay, utcTime } from '../format.js'
import { useNow } from '../useNow.js'
import { useTitle } from '../useTitle.js'

function Standing({ event }) {
  const loss = event.kind === 'visibility_loss'
  const heading = { visibility_loss: 'Withdrawn by', origin_change: 'Peers seeing it', flapping: 'Peers seeing it' }[event.kind]
  const covered = event.now.some((row) => row.covered_by)
  return (
    <div className="table">
      <table>
        <thead><tr><th scope="col">Prefix</th><th scope="col">{heading}</th>{covered && <th scope="col">Covered by</th>}</tr></thead>
        <tbody>
          {event.now.map((row) => (
            <tr key={row.prefix}>
              <th scope="row"><Link className="code" to={`/prefix/${row.prefix}`}>{row.prefix}</Link></th>
              <td>{loss && row.peers === 0 ? 'restored' : <>{count(row.peers)}{row.peers_usual > 0 && ` of ${count(Math.max(row.peers, row.peers_usual))}`}</>}</td>
              {covered && <td>{row.covered_by ? <Link className="code" to={`/prefix/${row.covered_by}`}>{row.covered_by}</Link> : 'none'}</td>}
            </tr>
          ))}
        </tbody>
      </table>
      {event.now.length < event.prefix_count && <p>Showing {count(event.now.length)} of {count(event.prefix_count)}.</p>}
    </div>
  )
}

function Path({ event }) {
  return (
    <section>
      <h2>Origin</h2>
      <div className="claim">
        <div><span>Usual origin</span><NetworkLink network={event.network} withCountry /></div>
        <div className="now"><span>{event.status === 'open' ? 'Current origin' : 'New origin'}</span><NetworkLink network={event.new_origin} withCountry /></div>
      </div>
      <p>RPKI: <strong>{RPKI[event.rpki]}</strong>{Object.keys(event.rpki_counts).length > 1 && ` for ${count(event.rpki_counts[event.rpki])} of ${count(event.prefix_count)}`}. {{
        valid: "A signed route authorization allows this origin, so it's probably a planned move.",
        not_found: "No route authorization covers this space, so the origin can't be checked.",
        invalid_origin: "Route authorizations exist for this space and don't include this network.",
        invalid_length: 'This network is authorized, but only for less specific prefixes.',
      }[event.rpki]}{event.rpki_checked_at && ` Checked ${utcTime(event.rpki_checked_at)} UTC.`}</p>
      {event.same_operator_hint && <p>The names suggest both networks belong to the same company.</p>}
      {event.as_path.length > 0 && (
        <>
          <h3>Example AS path</h3>
          <ol className="path">
            {event.as_path.map((hop, index) => (
              <li key={index} data-end={index === event.as_path.length - 1 || undefined}><Link to={`/as/${hop.asn}`}>{hop.name}</Link> <span className="code">AS{hop.asn}</span></li>
            ))}
          </ol>
        </>
      )}
    </section>
  )
}

const CAUSE = {
  visibility_loss: "BGP doesn't say why a route was withdrawn. It could be a fault, maintenance or deliberate. Some traffic may still arrive over a default route.",
  origin_change: 'This can be a hijack or a typo, but also a new provider, DDoS protection or a move between two networks of one company.',
  flapping: 'Usually a bad link or a misbehaving router.',
}

export function EventPage() {
  const { id } = useParams()
  const now = useNow()
  const { data, error, reload } = useApi(`/v1/events/${id}`, 15_000)
  const { spread, ...event } = data ?? {}
  // Keep the first copy, so refreshing the event doesn't restart the replay.
  const [began, setBegan] = useState(null)
  if (spread && (began?.prefix !== spread.prefix || began?.started_at !== spread.started_at)) setBegan(spread)
  useTitle(event.summary ?? 'Event')
  if (error && !data) return <div className="page"><Problem error={error} retry={reload} /></div>
  if (!data) return <div className="page"><Loading what="Loading event" /></div>
  const json = JSON.stringify(event, null, 2)
  const first = event.prefixes[0]

  return (
    <article className="page event">
      <div className="band">
        <p className="kind">{KINDS[event.kind].name} <span className={event.status === 'open' ? 'open' : undefined}>{outcome(event, now)}</span> <Copy text={location.href} label="Copy link" /></p>
        <h1>{headline(event).text}</h1>
        <figure className="event-line">
          <RouteLine event={event} width={600} height={30} />
          <figcaption><span>10 min before</span><span>{utcTime(event.started_at)}</span><span>50 min after</span></figcaption>
        </figure>
      <dl className="facts">
        <div><dt>Network</dt><dd><NetworkLink network={event.network} withCountry /></dd></div>
        <div><dt>Started</dt><dd><time dateTime={event.started_at} title={localTime(event.started_at)}>{utcTime(event.started_at)} UTC, {utcDay(event.started_at)}</time></dd></div>
        <div><dt>Duration</dt><dd>{duration(event.ended_at ? event.duration_seconds : (now - Date.parse(event.started_at)) / 1000)}</dd></div>
        {event.kind === 'visibility_loss' && <div><dt>Peers that withdrew it</dt><dd>{count(event.peers)} of {count(Math.max(event.peers, event.peers_usual))}</dd></div>}
        {event.kind === 'origin_change' && <div><dt>RPKI</dt><dd>{RPKI[event.rpki]}</dd></div>}
        <div><dt>{event.addresses_dark ? 'IPv4 addresses without a route' : 'Prefixes'}</dt><dd>{event.addresses_dark ? count(event.addresses_dark) : `${count(event.prefix_count)}${event.prefixes_usual ? ` of ${count(event.prefixes_usual)}` : ''}`}</dd></div>
      </dl>
      {began && <Spread kind={event.kind} spread={began} usual={event.peers_usual} />}
      </div>
      <div className="split">
        <div>
          {event.kind === 'origin_change' && <Path event={event} />}
          <section>
            <h2>Prefixes</h2>
            <Standing event={event} />
          </section>
          <section>
            <h2>Timeline</h2>
            <ol className="timeline">
              {event.timeline.map((entry, index) => (
                <li key={index}><time dateTime={entry.at} title={localTime(entry.at)}>{new Date(entry.at).toISOString().slice(11, 19)}</time><span>{entry.text}</span></li>
              ))}
            </ol>
          </section>
          <section>
            <h2>Cause</h2>
            <p>{CAUSE[event.kind]}</p>
          </section>
        </div>
        <aside>
          <section>
            <h2>Other sources</h2>
            <ul className="plain">
              {[
                ['bgp.tools', `https://bgp.tools/as/${event.network.asn}`],
                ['Cloudflare Radar', `https://radar.cloudflare.com/routing/as${event.network.asn}`],
                ['RIPEstat', `https://stat.ripe.net/${first ?? `AS${event.network.asn}`}`],
              ].map(([name, url], index) => <Fragment key={name}><li><a href={url} rel="noreferrer">{name}{index === 2 && first ? `, for ${first}` : ''}</a></li></Fragment>)}
            </ul>
          </section>
          <details>
            <summary>JSON</summary>
            <pre tabIndex={0}><code>{json}</code></pre>
            <Copy text={json} />
          </details>
        </aside>
      </div>
    </article>
  )
}
