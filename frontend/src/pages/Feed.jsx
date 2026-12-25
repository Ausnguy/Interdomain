import { useCallback, useId, useMemo, useState } from 'react'
import { request } from '../api.js'
import { Code } from '../components/Bits.jsx'
import { KindLine } from '../components/RouteLine.jsx'
import { feedQuery, KINDS } from '../format.js'
import { feedAddress, useFeed } from '../live.js'
import { useTitle } from '../useTitle.js'

const split = (text) => text.split(/[\s,]+/).filter(Boolean)
const EMPTY = { kinds: [], asns: '', prefixes: '', countries: '', min_severity: 'low' }

/** Form values to a filter the server accepts, plus any errors. */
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
  Terminal: (query, host) => `# Plain text, one line per event
curl -N "${host}/v1/tail${with5(query)}"

# Full JSON, as server-sent events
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
  // Start with the last five so the list isn't empty.
  const state = useFeed(with5(query), onMessage)

  return (
    <div className="console">
      <div className="console-bar">
        <code>{feedAddress(query)}</code>
        <button type="button" className="quiet" onClick={() => setPaused(!paused)}>{paused ? 'Resume' : 'Pause'}</button>
      </div>
      <ol tabIndex={0} aria-label="Messages, newest first">
        {lines.map(({ key, at, message }) => (
          <li key={key} data-type={message.type}>
            <time>{at}</time>
            {message.type === 'event' ? (
              <details>
                <summary><KindLine kind={message.event.kind} width={24} height={12} /> {message.change}: {message.event.summary}</summary>
                <pre tabIndex={0}><code>{JSON.stringify(message, null, 2)}</code></pre>
              </details>
            ) : (
              <code>{JSON.stringify(message)}</code>
            )}
          </li>
        ))}
      </ol>
      <p className="console-state" role="status">
        {{ connecting: 'Connecting', down: 'Disconnected, retrying', open: paused ? 'Paused' : 'Connected' }[state]}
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
      <div className="key-made" role="status">
        <h3>Your new key</h3>
        <p>Copy it now. Only a hash is stored, so it can't be shown again.</p>
        <Code label="Your API key">{state.key}</Code>
        <p>Send it as a header: <code>Authorization: Bearer idk_…</code></p>
        <p>To revoke it:</p>
        <Code label="Command to revoke the key">{`curl -X DELETE -H "Authorization: Bearer $KEY" ${location.origin}/v1/keys/current`}</Code>
      </div>
    )
  }

  return (
    <form className="key-form" onSubmit={create}>
      <label htmlFor={id}>Key name</label>
      <input id={id} value={label} onChange={(event) => setLabel(event.target.value)} required maxLength={60} placeholder="Office alert bot" aria-describedby={`${id}-help`} />
      <p id={`${id}-help`}>Only used to tell your keys apart. You don't need an email address.</p>
      <button type="submit" disabled={state.busy}>{state.busy ? 'Creating' : 'Create key'}</button>
      {state.error && <p className="problem" role="alert">{state.error}</p>}
    </form>
  )
}

const FIELDS = [
  ['id', 'Same for every message about this event.'],
  ['kind', 'visibility_loss, origin_change or flapping.'],
  ['severity', 'low, medium or high. Depends on the share of the network affected, or on the RPKI result.'],
  ['status', 'open or closed. outcome is set when it closes: restored, reverted, not_restored, settled or interrupted.'],
  ['network', 'asn, name and country of the network that normally announces the route.'],
  ['new_origin', 'Origin changes only: the network announcing it now. The RPKI result is in rpki.'],
  ['prefixes', 'The first 50. prefix_count has the total.'],
  ['now', 'Current state of each listed prefix, and the less specific route covering it, if any.'],
  ['peers', 'The most peers that saw it at once. peers_usual is how many normally carry the route.'],
  ['summary', 'The event in one sentence.'],
]

export function Feed() {
  useTitle('Event feed')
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
      <div className="band">
        <h1>Event feed</h1>
        <p>
          Subscribe over a websocket, server-sent events or plain text. RIS Live sends thousands of messages a second. This feed sends a few a minute, grouped by network and checked against RPKI. You don't need a key.
        </p>
      </div>

      <div className="bench">
        <form className="filter-form" onSubmit={(event) => event.preventDefault()}>
          <h2>Filter</h2>
          <fieldset>
            <legend>Kind</legend>
            {Object.entries(KINDS).map(([kind, { name }]) => (
              <label key={kind} className="check">
                <input type="checkbox" checked={form.kinds.includes(kind)} onChange={(event) => setForm({ ...form, kinds: event.target.checked ? [...form.kinds, kind] : form.kinds.filter((k) => k !== kind) })} />
                <KindLine kind={kind} /> {name}
              </label>
            ))}
          </fieldset>
          {text('asns', 'AS numbers', '13335, 7922')}
          {text('prefixes', 'Prefixes', '1.1.1.0/24')}
          {text('countries', 'Countries', 'US, DE')}
          <div>
            <label htmlFor={`${id}-severity`}>Minimum severity</label>
            <select id={`${id}-severity`} value={form.min_severity} onChange={set('min_severity')}>
              <option value="low">Low</option><option value="medium">Medium</option><option value="high">High</option>
            </select>
          </div>
          {query && <button type="button" className="quiet" onClick={() => setForm(EMPTY)}>Clear</button>}
        </form>
        <Console key={query} query={query} />
      </div>

      <section>
        <div className="log-head">
          <h2>Example</h2>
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
            <h2>Reconnecting</h2>
            <p>Each message has a <code>seq</code>. Reconnect with <code>after=</code> and the last one you handled to get everything since, up to seven days back. If you were gone longer than that, the first message is a <code>gap</code>. Use <code>last=5</code> on a first connection to start with the five newest messages.</p>
            <p>An event is sent when it opens, whenever it changes and when it closes, always with the same <code>id</code>.</p>
          </section>
          <section>
            <h2>Event fields</h2>
            <dl className="fields">{FIELDS.map(([name, meaning]) => <div key={name}><dt className="code">{name}</dt><dd>{meaning}</dd></div>)}</dl>
            <p>Past events, networks and prefixes are available over HTTP. See the <a href="/openapi.json">OpenAPI description</a>.</p>
          </section>
        </div>
        <aside>
          <section>
            <h2>Limits and keys</h2>
            <table>
              <thead><tr><td /><th scope="col">No key</th><th scope="col">With a key</th></tr></thead>
              <tbody>
                <tr><th scope="row">Requests a minute</th><td>240</td><td>1,200</td></tr>
                <tr><th scope="row">Open streams</th><td>10</td><td>20</td></tr>
              </tbody>
            </table>
            <KeyForm />
          </section>
        </aside>
      </div>
    </div>
  )
}
