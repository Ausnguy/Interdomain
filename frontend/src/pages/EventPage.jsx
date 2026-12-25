import { Fragment, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { useApi } from '../api.js'
import { Copy, Loading, NetworkLink, Problem } from '../components/Bits.jsx'
import { Mark } from '../components/Mark.jsx'
import { Spread } from '../components/Spread.jsx'
import { count, duration, KINDS, localTime, outcome, plural, RPKI, utcDay, utcTime } from '../format.js'
import { useNow } from '../useNow.js'
import { useTitle } from '../useTitle.js'

/** One dot per vantage point. The hollow ones no longer have a route. */
function VantagePoints({ gone, usual }) {
  return (
    <figure className="points">
      <div aria-hidden="true">
        {Array.from({ length: usual }, (_, index) => <i key={index} data-gone={index < gone || undefined} />)}
      </div>
      <figcaption>
        {count(gone)} of the {plural(usual, 'vantage point')} that normally carry this route withdrew it.
        {usual - gone > 0 ? ` ${count(usual - gone)} said nothing, which can mean they still have it.` : ' That is all of them.'}
      </figcaption>
    </figure>
  )
}

function Path({ event }) {
  return (
    <section>
      <h2>Who says it's theirs</h2>
      <div className="claim">
        <div><span>Normally</span><NetworkLink network={event.network} withCountry /></div>
        <div className="now"><span>Now also</span><NetworkLink network={event.new_origin} withCountry /></div>
      </div>
      <p>RPKI: <strong>{RPKI[event.rpki]}</strong>. {{
        valid: 'The owner has signed a statement that allows this. Most likely a planned move.',
        not_found: 'The owner has not published who may announce this space, so there is nothing to check against.',
        invalid_origin: 'The owner has published who may announce this space, and this network is not on the list.',
        invalid_length: 'The network is allowed, but not for a prefix this specific.',
      }[event.rpki]}</p>
      {event.same_operator_hint && <p>The two names look like one company. Probably housekeeping.</p>}
      {event.as_path.length > 0 && (
        <>
          <h3>One path we saw, {plural(event.as_path.length, 'network')} long</h3>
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

const UNKNOWN = {
  visibility_loss: 'Whether this was a fault, maintenance or a deliberate withdrawal. Whether users noticed: traffic can still get through on a less specific route or a default.',
  origin_change: 'Whether this was planned. A changed origin can be a hijack, a typo, a new provider, DDoS protection or two offices of one company.',
  flapping: 'What is broken. Flapping usually means a bad link or a misbehaving router, but the routes only show the symptom.',
}

export function EventPage() {
  const { id } = useParams()
  const now = useNow()
  const { data, error, reload } = useApi(`/v1/events/${id}`, 15_000)
  const { spread, ...event } = data ?? {}
  // How it began never changes, so a refresh must not restart the replay.
  const [began, setBegan] = useState(null)
  if (spread && (began?.prefix !== spread.prefix || began?.started_at !== spread.started_at)) setBegan(spread)
  useTitle(event.summary ?? 'Event')
  if (error && !data) return <div className="page"><Problem error={error} retry={reload} /></div>
  if (!data) return <div className="page"><Loading what="Fetching the event" /></div>
  const json = JSON.stringify(event, null, 2)
  const first = event.prefixes[0]

  return (
    <article className="page event">
      <div className="head">
        <p className="kind"><Mark kind={event.kind} severity="high" /> {KINDS[event.kind].name}, <span className={event.status === 'open' ? `open ${event.kind}` : undefined}>{outcome(event, now)}</span></p>
        <h1>{event.summary}</h1>
        <p><Copy text={location.href} label="Copy link" /></p>
      </div>
      <dl className="facts">
        <div><dt>Network</dt><dd><NetworkLink network={event.network} withCountry /></dd></div>
        <div><dt>Started</dt><dd><time dateTime={event.started_at} title={localTime(event.started_at)}>{utcTime(event.started_at)} UTC, {utcDay(event.started_at)}</time></dd></div>
        <div><dt>{event.ended_at ? 'Lasted' : 'So far'}</dt><dd>{duration(event.ended_at ? event.duration_seconds : (now - Date.parse(event.started_at)) / 1000)}</dd></div>
        <div><dt>Prefixes</dt><dd>{count(event.prefix_count)}{event.prefixes_usual ? ` of the ${count(event.prefixes_usual)} it normally announces` : ''}</dd></div>
      </dl>
      {began && <Spread kind={event.kind} spread={began} usual={event.peers_usual} />}
      <div className="split">
        <div>
          {event.kind === 'visibility_loss' && !began && <section><h2>Who noticed</h2><VantagePoints gone={event.peers} usual={event.peers_usual} /></section>}
          {event.kind === 'origin_change' && <Path event={event} />}
          <section>
            <h2>How it went</h2>
            <ol className="timeline">
              {event.timeline.map((entry, index) => (
                <li key={index}><time dateTime={entry.at} title={localTime(entry.at)}>{new Date(entry.at).toISOString().slice(11, 19)}</time><span>{entry.text}</span></li>
              ))}
            </ol>
          </section>
          <section>
            <h2>What we can't tell</h2>
            <p>{UNKNOWN[event.kind]}</p>
          </section>
        </div>
        <aside>
          <section className="card">
            <h2>{event.status === 'open' && event.kind === 'visibility_loss' ? 'Still gone' : 'Prefixes'}</h2>
            <ul className="prefixes">
              {event.prefixes.map((prefix) => <li key={prefix}><Link className="code" to={`/prefix/${prefix}`}>{prefix}</Link></li>)}
            </ul>
            {event.prefixes.length === 50 && <p>The first 50.</p>}
          </section>
          <section className="card">
            <h2>Second opinions</h2>
            <ul className="plain">
              {[
                ['bgp.tools', `https://bgp.tools/as/${event.network.asn}`],
                ['Cloudflare Radar', `https://radar.cloudflare.com/routing/as${event.network.asn}`],
                ['RIPEstat', `https://stat.ripe.net/${first ?? `AS${event.network.asn}`}`],
              ].map(([name, url], index) => <Fragment key={name}><li><a href={url} rel="noreferrer">{name}{index === 2 && first ? `, for ${first}` : ''}</a></li></Fragment>)}
            </ul>
          </section>
          <details className="card">
            <summary>The raw event</summary>
            <pre tabIndex={0}><code>{json}</code></pre>
            <Copy text={json} />
          </details>
        </aside>
      </div>
    </article>
  )
}
