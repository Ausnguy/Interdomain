import { useCallback, useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { request, useApi } from '../api.js'
import { Code, Loading, Problem } from '../components/Bits.jsx'
import { EventLog } from '../components/EventLog.jsx'
import { Search } from '../components/Search.jsx'
import { Sieve } from '../components/Sieve.jsx'
import { count, duration, KINDS, plural, utcTime } from '../format.js'
import { useFeed } from '../live.js'
import { pin, usePinned } from '../pinned.js'
import { useNow } from '../useNow.js'
import { useTitle } from '../useTitle.js'

function Headline({ status }) {
  if (!status) return <h1>&nbsp;</h1>
  const { announcements, withdrawals, events } = status.last_hour
  const updates = announcements + withdrawals

  if (status.state === 'offline') {
    return (
      <>
        <h1>Our feed stopped. The internet probably didn't.</h1>
        <p className="lead">
          {status.last_message_at ? `Last heard from it at ${utcTime(status.last_message_at)} UTC. Everything below is from before that.` : 'Nothing has arrived yet.'}
        </p>
      </>
    )
  }

  return (
    <>
      <h1>
        {count(updates)} routing updates in the last hour. {events ? `${count(events)} ${events === 1 ? 'thing' : 'things'} actually happened.` : status.state === 'learning' ? 'Give us a minute to understand them.' : 'Nothing worth waking anyone for.'}
      </h1>
      <p className="lead">
        {status.state === 'learning'
          ? 'The detector just started. It listens for 15 minutes before it says anything, so the first events are on their way.'
          : 'BGP is how networks tell each other where everything is. It never stops talking. We read all of it and keep the parts where something broke.'}
      </p>
    </>
  )
}

function YourNetwork() {
  const pinned = usePinned()
  const now = useNow()
  const { data: guess } = useApi(pinned ? null : '/v1/me/network')
  const { data } = useApi(pinned ? `/v1/events?asn=${pinned.asn}&limit=1` : null, 30_000)
  const last = data?.events[0]

  if (pinned) {
    return (
      <section className="card" aria-labelledby="you">
        <h2 id="you">{pinned.name}</h2>
        <p>
          {!data ? 'Checking…' : !last ? 'Nothing from us in the last 30 days.' : last.status === 'open' ? (
            <>Something is going on. <Link to={`/event/${last.id}`}>{last.summary}</Link></>
          ) : (
            <>Fine right now. Last event {duration((now - Date.parse(last.started_at)) / 1000)} ago: <Link to={`/event/${last.id}`}>{last.summary}</Link></>
          )}
        </p>
        <p className="card-actions">
          <Link to={`/as/${pinned.asn}`}>Open its page</Link>
          <button type="button" className="quiet" onClick={() => pin(null)}>Unpin</button>
        </p>
      </section>
    )
  }

  return (
    <section className="card" aria-labelledby="you">
      <h2 id="you">Is it you, or the internet?</h2>
      <Search large label="Look up your network" placeholder="Comcast, AS7922, 1.1.1.1" />
      {guess?.network && (
        <p>You seem to be on <Link to={`/as/${guess.network.asn}`}>{guess.network.name}</Link>. <button type="button" className="quiet" onClick={() => pin(guess.network)}>Pin it here</button></p>
      )}
    </section>
  )
}

const LEVELS = { medium: 'Notable', low: 'Everything' }

export function Home() {
  useTitle('')
  const [kind, setKind] = useState('')
  const [level, setLevel] = useState('low')
  const [minute, setMinute] = useState(null)
  const [live, setLive] = useState(null)
  const [arrived, setArrived] = useState([])
  const [more, setMore] = useState({ key: '', pages: [], cursor: undefined, busy: false, error: null })
  const status = useApi('/v1/status', 10_000)
  const activity = useApi('/v1/activity', 20_000)
  const path = `/v1/events?limit=50&min_severity=${level}${kind ? `&kind=${kind}` : ''}`
  const log = useApi(path)

  const onMessage = useCallback((message) => {
    if (message.type === 'pulse' && message.at) {
      setLive((old) => {
        const at = Math.floor(Date.parse(message.at) / 60000) * 60000
        const same = old?.minute === at
        return {
          minute: at,
          count: (old?.count ?? 0) + 1,
          second: message.announcements + message.withdrawals,
          withdrawnSecond: message.withdrawals,
          announcements: (same ? old.announcements : 0) + message.announcements,
          withdrawals: (same ? old.withdrawals : 0) + message.withdrawals,
        }
      })
    } else if (message.type === 'event') {
      setArrived((old) => [message, ...old.filter((m) => m.event.id !== message.event.id)].slice(0, 200))
    }
  }, [])
  const feed = useFeed('?pulse=1', onMessage)

  // Changes to rows already on screen apply at once. New rows wait behind a
  // button, so the list never moves under someone who is reading it.
  const [admitted, setAdmitted] = useState(() => new Set())
  const { rows, waiting } = useMemo(() => {
    const wanted = (event) => (!kind || event.kind === kind) && (level === 'low' || event.severity !== 'low')
    const latest = new Map(arrived.map((m) => [m.event.id, m.event]))
    const base = [...(log.data?.events ?? []), ...(more.key === path ? more.pages : [])]
    const known = new Set(base.map((e) => e.id))
    const fresh = [...latest.values()].filter((e) => !known.has(e.id) && wanted(e))
    return {
      rows: [...fresh.filter((e) => admitted.has(e.id)), ...base.map((e) => latest.get(e.id) ?? e)].sort((a, b) => b.started_at.localeCompare(a.started_at)),
      waiting: fresh.filter((e) => !admitted.has(e.id)),
    }
  }, [log.data, more, arrived, admitted, kind, level, path])

  const picture = useMemo(() => {
    if (!activity.data) return null
    const known = new Set(activity.data.events.map((e) => e.id))
    return { ...activity.data, events: [...activity.data.events, ...arrived.map((m) => m.event).filter((e) => !known.has(e.id))] }
  }, [activity.data, arrived])

  const visible = minute ? rows.filter((e) => e.started_at.slice(0, 16) === minute.slice(0, 16)) : rows
  const cursor = more.key === path && more.pages.length ? more.cursor : log.data?.next_cursor

  const loadMore = async () => {
    setMore((old) => ({ ...(old.key === path ? old : { key: path, pages: [] }), busy: true, error: null }))
    try {
      const page = await request(`${path}&cursor=${cursor}`)
      setMore((old) => ({ key: path, pages: [...(old.key === path ? old.pages : []), ...page.events], cursor: page.next_cursor, busy: false, error: null }))
    } catch (error) {
      setMore((old) => ({ ...old, busy: false, error }))
    }
  }

  return (
    <div className="page">
      <div className="head"><Headline status={status.data} /></div>
      {picture ? (
        <Sieve activity={picture} live={live} stale={status.data?.state === 'offline'} selected={minute} onSelect={setMinute} />
      ) : activity.error ? <Problem error={activity.error} retry={activity.reload} /> : <div className="sieve-wait" />}

      <div className="split">
        <section aria-labelledby="log-title">
          <div className="log-head">
            <h2 id="log-title">{minute ? `Started at ${utcTime(minute)} UTC` : 'What happened'}</h2>
            {minute && <button type="button" className="quiet" onClick={() => setMinute(null)}>Show every minute</button>}
            <div className="filters">
              <label>
                <span className="sr">Kind of event</span>
                <select value={kind} onChange={(event) => setKind(event.target.value)}>
                  <option value="">All kinds</option>
                  {Object.entries(KINDS).map(([value, { name }]) => <option key={value} value={value}>{name}</option>)}
                </select>
              </label>
              <fieldset className="switch">
                <legend className="sr">How big</legend>
                {Object.entries(LEVELS).map(([value, name]) => (
                  <label key={value}><input type="radio" name="level" checked={level === value} onChange={() => setLevel(value)} />{name}</label>
                ))}
              </fieldset>
            </div>
          </div>
          <div className="arrivals" aria-live="polite">
            {waiting.length > 0 && !minute && (
              <button type="button" onClick={() => setAdmitted((old) => new Set([...old, ...waiting.map((e) => e.id)]))}>
                Show {plural(waiting.length, 'new event')}
              </button>
            )}
            {feed === 'down' && <p>The live connection dropped. Reconnecting, and nothing will be missed.</p>}
          </div>
          {log.error && !log.data ? <Problem error={log.error} retry={log.reload} /> : !log.data ? <Loading what="Fetching the log" /> : (
            <EventLog
              events={visible}
              fresh={admitted}
              empty={minute ? <p>Nothing started in that minute.</p> : <p>Quiet. BGP is still noisy, but nothing crossed our thresholds.</p>}
            />
          )}
          {!minute && cursor && <button type="button" onClick={loadMore} disabled={more.busy}>{more.busy ? 'Loading older events' : 'Load older events'}</button>}
          {more.error && <p className="problem" role="alert">{more.error.message}</p>}
        </section>
        <aside>
          <YourNetwork />
          <section className="card" aria-labelledby="take">
            <h2 id="take">Take it with you</h2>
            <p>The same events, pushed the second we know. No account, no parsing.</p>
            <Code label="Command to follow the feed">{`curl -N ${location.origin}/v1/sse?last=5`}</Code>
            <p className="card-actions"><Link to="/feed">Filter it, or use a websocket</Link></p>
          </section>
        </aside>
      </div>
    </div>
  )
}
