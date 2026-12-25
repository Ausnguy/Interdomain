import { useCallback, useMemo, useRef, useState } from 'react'
import { Link, useOutletContext } from 'react-router-dom'
import { request, useApi } from '../api.js'
import { Activity } from '../components/Activity.jsx'
import { Code, Loading, Problem } from '../components/Bits.jsx'
import { EventLog } from '../components/EventLog.jsx'
import { Search } from '../components/Search.jsx'
import { count, country, duration, KINDS, outcome, plural, utcTime } from '../format.js'
import { useFeed } from '../live.js'
import { pin, usePinned } from '../pinned.js'
import { useNow } from '../useNow.js'
import { useTitle } from '../useTitle.js'

function Summary({ status, error, retry }) {
  if (!status) {
    return error ? <p role="alert">{error.message} Retrying automatically. <button type="button" className="quiet" onClick={retry}>Retry now</button></p> : <p>&nbsp;</p>
  }
  if (status.state === 'offline') {
    return <p>{status.last_message_at ? `No data since ${utcTime(status.last_message_at)} UTC. The events below are from before that.` : 'No data has arrived yet.'}</p>
  }
  const { announcements, withdrawals, events, notable_events: notable, minutes_heard: minutes } = status.last_hour
  // After a gap or a fresh start there is less than an hour of data.
  const span = minutes >= 58 ? 'the last hour' : `the ${plural(minutes, 'minute')} of data we have`
  return (
    <p>
      {status.state === 'learning'
        ? 'The detector has just restarted and reports nothing for the first 15 minutes.'
        : `${count(announcements + withdrawals)} BGP updates in ${span}. ${plural(events, 'event')} detected, ${count(notable)} of them medium or high severity.`}
    </p>
  )
}

function Largest() {
  const now = useNow()
  const { data } = useApi('/v1/events?status=open&min_severity=medium&order=impact&limit=5', 20_000)
  if (!data?.events.length) return null
  return (
    <section aria-labelledby="largest">
      <h2 id="largest">Largest open events</h2>
      <ul className="plain">
        {data.events.map((event) => (
          <li key={event.id}>
            <Link to={`/event/${event.id}`}>{event.summary}</Link>
            <p className="note">{outcome(event, now)}{event.network.country && `, ${country(event.network.country)}`}</p>
          </li>
        ))}
      </ul>
    </section>
  )
}

function YourNetwork() {
  const pinned = usePinned()
  const now = useNow()
  const { data: guess } = useApi(pinned ? null : '/v1/me/network')
  const { data } = useApi(pinned ? `/v1/events?asn=${pinned.asn}&limit=30` : null, 30_000)
  const last = data?.events.find((event) => event.status === 'open') ?? data?.events[0]

  if (pinned) {
    return (
      <section aria-labelledby="you">
        <h2 id="you">{pinned.name}</h2>
        <p>
          {!data ? 'Checking…' : !last ? 'No events recorded.' : last.status === 'open' ? (
            <>Open event: <Link to={`/event/${last.id}`}>{last.summary}</Link></>
          ) : (
            <>No open events. The last was {duration((now - Date.parse(last.started_at)) / 1000)} ago: <Link to={`/event/${last.id}`}>{last.summary}</Link></>
          )}
        </p>
        <p className="card-actions">
          <Link to={`/as/${pinned.asn}`}>Network page</Link>
          <button type="button" className="quiet" onClick={() => pin(null)}>Unpin</button>
        </p>
      </section>
    )
  }

  return (
    <section aria-labelledby="you">
      <h2 id="you">Check your network</h2>
      <Search large label="Name, AS number or IP address" placeholder="Comcast, AS7922, 1.1.1.1" />
      {guess?.network && (
        <p>You're on <Link to={`/as/${guess.network.asn}`}>{guess.network.name}</Link>. <button type="button" className="quiet" onClick={() => pin(guess.network)}>Pin</button></p>
      )}
    </section>
  )
}

const LEVELS = { medium: 'Medium and high', low: 'All' }

export function Home() {
  useTitle('')
  const [kind, setKind] = useState('')
  const [level, setLevel] = useState('medium')
  const [minute, setMinute] = useState(null)
  const [live, setLive] = useState(null)
  const [arrived, setArrived] = useState([])
  const [more, setMore] = useState({ key: '', pages: [], cursor: undefined, busy: false, error: null })
  const status = useOutletContext()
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
          announcements: (same ? old.announcements : 0) + message.announcements,
          withdrawals: (same ? old.withdrawals : 0) + message.withdrawals,
        }
      })
    } else if (message.type === 'event') {
      setArrived((old) => [message, ...old.filter((m) => m.event.id !== message.event.id)]
        // Rows on screen are updated from this list, so keep more than one page.
        .slice(0, 3000))
    }
  }, [])
  const feed = useFeed('?pulse=1', onMessage)

  // Changes to rows already on screen apply at once. New rows wait behind a
  // button, so the list doesn't move while someone is reading it.
  const [admitted, setAdmitted] = useState(() => new Set())
  const { rows, waiting } = useMemo(() => {
    const wanted = (event) => (!kind || event.kind === kind) && (level === 'low' || event.severity !== 'low')
    const latest = new Map(arrived.map((m) => [m.event.id, m.event]))
    const base = [...(log.data?.events ?? []), ...(more.key === path ? more.pages : [])]
    const known = new Set(base.map((e) => e.id))
    // An update to an event older than the loaded pages is not a new event.
    const reach = base.length && (more.key === path && more.pages.length ? more.cursor : log.data?.next_cursor) ? base.at(-1).started_at : ''
    const fresh = [...latest.values()].filter((e) => !known.has(e.id) && e.started_at >= reach && wanted(e))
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

  // The minute may hold events that aren't loaded yet, so fetch it separately.
  const from = minute && new Date(minute).toISOString()
  const picked = useApi(minute ? `${path}&limit=100&since=${from}&until=${new Date(Date.parse(minute) + 60_000).toISOString()}`.replace('limit=50&', '') : null)
  const visible = minute ? picked.data?.events : rows
  const title = useRef(null)
  const showEverything = () => {
    setMinute(null)
    title.current.focus()
  }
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
      <div className="band">
      <h1>Live BGP events</h1>
      <Summary status={status.data} error={status.error} retry={status.reload} />
      {picture ? (
        <Activity activity={picture} live={live} stale={status.data?.state === 'offline'} selected={minute} onSelect={setMinute} />
      ) : <div className="activity-wait" />}
      </div>

      <div className="split">
        <section aria-labelledby="log-title">
          <div className="log-head">
            <h2 id="log-title" ref={title} tabIndex={-1}>{minute ? `Events from ${utcTime(minute)} UTC` : 'Events'}</h2>
            {minute && <button type="button" className="quiet" onClick={showEverything}>Show all</button>}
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
              <button type="button" onClick={() => {
                setAdmitted((old) => new Set([...old, ...waiting.map((e) => e.id)]))
                title.current.focus()
              }}>
                Show {plural(waiting.length, 'new event')}
              </button>
            )}
            {feed === 'down' && <p>Live updates disconnected. Reconnecting.</p>}
          </div>
          {(log.error && !log.data) || picked.error ? status.data && <Problem error={log.error ?? picked.error} retry={log.reload} /> : !log.data || !visible ? <Loading what="Loading events" /> : (
            <EventLog
              events={visible}
              fresh={admitted}
              empty={minute ? <p>No events started in this minute.</p> : <p>{level === 'medium' ? 'No medium or high severity events. Choose All to see the low ones.' : 'No events.'}</p>}
            />
          )}
          {!minute && cursor && <button type="button" onClick={loadMore} disabled={more.busy}>{more.busy ? 'Loading' : 'Load older events'}</button>}
          {more.error && <p className="problem" role="alert">{more.error.message}</p>}
        </section>
        <aside>
          <YourNetwork />
          <Largest />
          <section aria-labelledby="take">
            <h2 id="take">Event feed</h2>
            <p>These events as they happen, one per line. No account needed.</p>
            <Code label="Command to follow the feed">{`curl -N "${location.origin}/v1/tail?last=9"`}</Code>
            <p className="card-actions"><Link to="/feed">Filters, websocket and API</Link></p>
          </section>
        </aside>
      </div>
    </div>
  )
}
