import { Link, useOutletContext, useParams } from 'react-router-dom'
import { useApi } from '../api.js'
import { Code, Loading, NetworkLink, Problem } from '../components/Bits.jsx'
import { EventLog } from '../components/EventLog.jsx'
import { count, since } from '../format.js'
import { useTitle } from '../useTitle.js'

export function PrefixPage() {
  const prefix = useParams()['*']
  const { data, error, reload } = useApi(`/v1/prefixes/${encodeURI(prefix)}`, 30_000)
  const { data: status } = useOutletContext()
  useTitle(prefix)
  if (error && !data) return <div className="page"><Problem error={error} retry={reload} /></div>
  if (!data) return <div className="page"><Loading what="Loading prefix" /></div>
  const [best] = data.routes
  const rivals = data.routes.filter((route) => route.prefix === best?.prefix)

  return (
    <div className="page">
      <div className="band">
        <h1>{prefix}</h1>
        <p>
          {!best ? "Not announced in RIPE's latest snapshot, which can be up to eight hours old." : rivals.length > 1 ? (
            <>{count(rivals.length)} networks announce {best.prefix}. This is often intentional.</>
          ) : (
            <><NetworkLink network={best.network} /> announces it{best.prefix === data.prefix ? '' : ` as part of ${best.prefix}`}, seen by {count(best.peers_usual)} RIS peers.</>
          )}
        </p>
      </div>
      <div className="split">
        <section>
          <h2>Events</h2>
          <EventLog events={data.events} empty={<p>No events recorded {since(status?.recording_since)}.</p>} />
        </section>
        <aside>
          <section>
            <h2>Follow this prefix</h2>
            <Code label="Command to follow this prefix">{`curl -N "${location.origin}/v1/tail?prefix=${data.prefix}&last=5"`}</Code>
          </section>
          {data.routes.length > 0 && (
            <section>
              <h2>Routes</h2>
              <ul className="plain">
                {data.routes.map((route) => (
                  <li key={`${route.prefix} ${route.network.asn}`}>
                    <Link className="code" to={`/prefix/${route.prefix}`}>{route.prefix}</Link><br />
                    <NetworkLink network={route.network} />
                  </li>
                ))}
              </ul>
            </section>
          )}
        </aside>
      </div>
    </div>
  )
}
