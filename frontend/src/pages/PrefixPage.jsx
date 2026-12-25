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
  if (!data) return <div className="page"><Loading what="Looking it up" /></div>
  const [best] = data.routes
  const rivals = data.routes.filter((route) => route.prefix === best?.prefix)

  return (
    <div className="page">
      <div className="head">
        <h1 className="code">{prefix}</h1>
        <p className="lead">
          {!best ? "Nobody was announcing this in RIPE's last snapshot. It may be unused, private, or newer than eight hours." : rivals.length > 1 ? (
            <>{count(rivals.length)} networks announce <span className="code">{best.prefix}</span>. That is often on purpose.</>
          ) : (
            <><NetworkLink network={best.network} /> announces it{best.prefix === data.prefix ? '' : <> as part of <span className="code">{best.prefix}</span></>}, and {count(best.peers_usual)} vantage points agree.</>
          )}
        </p>
      </div>
      <div className="split">
        <section>
          <h2>Events that touched it</h2>
          <EventLog events={data.events} empty={<p>None recorded {since(status?.recording_since)}.</p>} />
        </section>
        <aside>
          <section className="card">
            <h2>Get told when it breaks</h2>
            <p>Events that touch this address space, and nothing else.</p>
            <Code label="Command to follow this prefix">{`curl -N "${location.origin}/v1/tail?prefix=${data.prefix}&last=5"`}</Code>
          </section>
          {data.routes.length > 0 && (
            <section className="card">
              <h2>Routes that cover it</h2>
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
