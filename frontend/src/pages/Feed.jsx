import { useCallback, useId, useMemo, useState } from 'react'
import { request } from '../api.js'
import { Code } from '../components/Bits.jsx'
import { Mark } from '../components/Mark.jsx'
import { feedQuery, KINDS } from '../format.js'
import { feedAddress, useFeed } from '../live.js'
import { useTitle } from '../useTitle.js'

const split = (text) => text.split(/[\s,]+/).filter(Boolean)
const EMPTY = { kinds: [], asns: '', prefixes: '', countries: '', min_severity: 'low' }

/** Turn what was typed into a filter the server accepts, or say what is wrong. */
function parse(form) {
  const asns = split(form.asns).map((text) => text.replace(/^as/i, ''))
  const countries = split(form.countries).map((text) => text.toUpperCase())
  const prefixes = split(form.prefixes)
  const problems = {}
  if (asns.some((text) => !/^\d{1,10}$/.test(text))) problems.asns = 'Use AS numbers, like 13335.'
  if (countries.some((text) => !/^[A-Z]{2}$/.test(text))) problems.countries = 'Use two letters, like US.'
  if (prefixes.some((text) => !/^[\da-f:.]+\/\d{1,3}$/i.test(text))) problems.prefixes = 'Use prefixes, like 1.1.1.0/24.'
  return {
    problems,
    filter: {
      kinds: form.kinds,
      asns: problems.asns ? [] : asns,
      countries: problems.countries ? [] : countries,
      prefixes: problems.prefixes ? [] : prefixes,
      min_severity: form.min_severity,
    },
  }
}

const with5 = (query) => `${query ? `${query}&` : '?'}last=5`

const SNIPPETS = {
  Terminal: (query, host) => `# One sentence a line, for reading
curl -N "${host}/v1/tail${with5(query)}"

# Everything we know, for programs
curl -N "${host}/v1/sse${with5(query)}"`,
  Python: (query, host) => `import json, time
from websockets.sync.client import connect  # pip install websockets
from websockets.exceptions import WebSocketException

url = "${host.replace(/^http/, 'ws')}/v1/stream${query || '?'}"
resume = "last=5"

while True:
    try:
        with connect(f"{url}&{resume}") as ws:
            for text in ws:
                message = json.loads(text)
                if message["type"] == "event":
                    print(message["change"], message["event"]["summary"])
                    resume = f"after={message['seq']}"
    except (OSError, WebSocketException):
        pass
    time.sleep(5)`,
  JavaScript: (query, host) => `// Node 22 or newer
const ws = new WebSocket("${host.replace(/^http/, 'ws')}/v1/stream${with5(query)}");

ws.onmessage = ({ data }) => {
  const message = JSON.parse(data);
  if (message.type === "event") {
    console.log(message.change, message.event.summary);
  }
};`,
}

function Console({ query }) {
  const [lines, setLines] = useState([])
  const [paused, setPaused] = useState(false)
  const onMessage = useCallback((message) => {
    if (paused && message.type !== 'hello') return
    const at = new Date().toISOString().slice(11, 19)
    setLines((old) => [{ key: `${at}-${Math.random()}`, at, message }, ...old].slice(0, 40))
  }, [paused])
  // Start a little in the past, so there is something to see at once.
  const state = useFeed(with5(query), onMessage)

  return (
    <div className="console">
      <div className="console-bar">
        <span className="code">{feedAddress(query)}</span>
        <button type="button" className="quiet" onClick={() => setPaused(!paused)}>{paused ? 'Resume' : 'Pause'}</button>
      </div>
      <ol tabIndex={0} aria-label="Messages, newest first">
        {lines.map(({ key, at, message }) => (
          <li key={key} data-type={message.type}>
            <time>{at}</time>
            {message.type === 'event' ? (
              <details>
                <summary><Mark kind={message.event.kind} severity="low" /> {message.change}: {message.event.summary}</summary>
                <pre tabIndex={0}><code>{JSON.stringify(message, null, 2)}</code></pre>
              </details>
            ) : (
              <span className="code">{JSON.stringify(message)}</span>
            )}
          </li>
        ))}
      </ol>
      <p className="console-state" role="status">
        {{ connecting: 'Connecting.', down: 'Disconnected. Trying again.', open: paused ? 'Paused. Still connected.' : 'Connected. A heartbeat every 15 seconds tells quiet from broken.' }[state]}
      </p>
    </div>
  )
}

function KeyForm() {
  const id = useId()
  const [label, setLabel] = useState('')
  const [state, setState] = useState({ busy: false, error: null, key: null })

  const create = async (event) => {
    event.preventDefault()
    setState({ busy: true, error: null, key: null })
    try {
      const { key } = await request('/v1/keys', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ label }),
      })
      setState({ busy: false, error: null, key })
    } catch (error) {
      setState({ busy: false, error: error.message, key: null })
    }
  }

  if (state.key) {
    return (
      <div className="card" role="status">
        <h3>Save this now</h3>
        <p>We keep only a fingerprint of it, so we can't show it again.</p>
        <Code label="Your API key">{state.key}</Code>
        <p>Send it as a header: <span className="code">Authorization: Bearer idk_…</span></p>
        <p>To cancel it later:</p>
        <Code label="Command to revoke the key">{`curl -X DELETE -H "Authorization: Bearer $KEY" ${location.origin}/v1/keys/current`}</Code>
      </div>
    )
  }

  return (
    <form className="card key-form" onSubmit={create}>
      <label htmlFor={id}>What is it for?</label>
      <input id={id} value={label} onChange={(event) => setLabel(event.target.value)} required maxLength={60} placeholder="Office alert bot" aria-describedby={`${id}-help`} />
      <p id={`${id}-help`}>A name for you to recognise it by. No email, no password.</p>
      <button type="submit" disabled={state.busy}>{state.busy ? 'Creating the key' : 'Create a key'}</button>
      {state.error && <p className="problem" role="alert">{state.error}</p>}
    </form>
  )
}

const FIELDS = [
  ['id', 'Stays the same for the life of the event.'],
  ['kind', 'visibility_loss, origin_change or flapping.'],
  ['severity', 'low, medium or high. How much of the network is affected, or how wrong the origin looks.'],
  ['status', 'open or closed. When closed, outcome says how: restored, reverted, not_restored, settled or interrupted.'],
  ['network', 'asn, name and country of whoever normally owns the route.'],
  ['new_origin', 'Origin changes only: who announces it now. rpki says whether they may.'],
  ['prefixes', 'Up to 50 of them. prefix_count is the real number.'],
  ['now', 'Where each listed prefix stands this minute, and the broader route that still covers it, if there is one.'],
  ['peers', 'The most vantage points that agreed. peers_usual is how many normally carry the route.'],
  ['summary', 'One plain sentence. Safe to paste into a chat.'],
]

export function Feed() {
  useTitle('Get the feed')
  const id = useId()
  const [form, setForm] = useState(EMPTY)
  const [language, setLanguage] = useState('Terminal')
  const { filter, problems } = useMemo(() => parse(form), [form])
  const query = feedQuery(filter)
  const set = (field) => (event) => setForm({ ...form, [field]: event.target.value })
  const code = SNIPPETS[language](query, location.origin)

  const text = (field, label, placeholder) => (
    <div>
      <label htmlFor={`${id}-${field}`}>{label}</label>
      <input id={`${id}-${field}`} value={form[field]} onChange={set(field)} placeholder={placeholder} aria-invalid={Boolean(problems[field])} aria-describedby={problems[field] ? `${id}-${field}-bad` : undefined} autoComplete="off" spellCheck="false" maxLength={400} />
      {problems[field] && <p id={`${id}-${field}-bad`} className="problem">{problems[field]}</p>}
    </div>
  )

  return (
    <div className="page">
      <div className="head">
        <h1>You could read all of BGP yourself. Or you could read this.</h1>
        <p className="lead">
          The raw feed is thousands of messages a second, and most of them mean nothing. This one is a few a minute: grouped, checked against RPKI, with names attached. It works right now, without a key.
        </p>
      </div>

      <div className="bench">
        <form className="filter-form" onSubmit={(event) => event.preventDefault()}>
          <h2>Only send me</h2>
          <fieldset>
            <legend>Kinds</legend>
            {Object.entries(KINDS).map(([kind, { name }]) => (
              <label key={kind} className="check">
                <input type="checkbox" checked={form.kinds.includes(kind)} onChange={(event) => setForm({ ...form, kinds: event.target.checked ? [...form.kinds, kind] : form.kinds.filter((k) => k !== kind) })} />
                <Mark kind={kind} severity="low" /> {name}
              </label>
            ))}
          </fieldset>
          {text('asns', 'Networks', '13335, 7922')}
          {text('prefixes', 'Address space', '1.1.1.0/24')}
          {text('countries', 'Countries', 'US, DE')}
          <div>
            <label htmlFor={`${id}-severity`}>At least</label>
            <select id={`${id}-severity`} value={form.min_severity} onChange={set('min_severity')}>
              <option value="low">Low</option><option value="medium">Medium</option><option value="high">High</option>
            </select>
          </div>
          {query && <button type="button" className="quiet" onClick={() => setForm(EMPTY)}>Clear the filter</button>}
        </form>
        <Console key={query} query={query} />
      </div>

      <section>
        <div className="log-head">
          <h2>The same thing in your code</h2>
          <fieldset className="switch">
            <legend className="sr">Language</legend>
            {Object.keys(SNIPPETS).map((name) => (
              <label key={name}><input type="radio" name="language" checked={language === name} onChange={() => setLanguage(name)} />{name}</label>
            ))}
          </fieldset>
        </div>
        <Code label={`${language} example`}>{code}</Code>
      </section>

      <div className="split">
        <div>
          <section>
            <h2>If you get cut off</h2>
            <p>Every event carries a <span className="code">seq</span>. Reconnect with <span className="code">after=</span> and the last one you handled, and we replay what you missed, up to seven days back. For a first connection, <span className="code">last=5</span> starts with the five newest messages. If you were away longer, the first message is a <span className="code">gap</span>, so you never miss something without knowing.</p>
            <p>An event is sent when it opens, each time it changes, and once when it closes. Match them on <span className="code">id</span>.</p>
          </section>
          <section>
            <h2>What an event looks like</h2>
            <dl className="fields">{FIELDS.map(([name, meaning]) => <div key={name}><dt className="code">{name}</dt><dd>{meaning}</dd></div>)}</dl>
            <p>Older events, networks and prefixes come from the same place over plain HTTP: <a href="/openapi.json">the API description</a> lists everything.</p>
          </section>
        </div>
        <aside>
          <section>
            <h2>Need more room?</h2>
            <table>
              <thead><tr><td /><th scope="col">No key</th><th scope="col">With a key</th></tr></thead>
              <tbody>
                <tr><th scope="row">Requests a minute</th><td>240</td><td>1,200</td></tr>
                <tr><th scope="row">Open streams</th><td>10</td><td>20</td></tr>
              </tbody>
            </table>
            <p>Either way you get every event.</p>
            <KeyForm />
          </section>
        </aside>
      </div>
    </div>
  )
}
