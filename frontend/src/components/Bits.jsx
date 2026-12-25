import { useState } from 'react'
import { Link } from 'react-router-dom'
import { country } from '../format.js'

export function Problem({ error, retry }) {
  return (
    <div className="empty" role="alert">
      <p>{error.message}</p>
      {retry && error.status !== 404 && <button type="button" onClick={retry}>Try again</button>}
    </div>
  )
}

export const Loading = ({ what = 'Loading' }) => <p className="empty" role="status">{what}…</p>

export function NetworkLink({ network, withCountry }) {
  return (
    <span className="net">
      <Link to={`/as/${network.asn}`}>{network.name}</Link>{' '}
      <span className="code">AS{network.asn}</span>
      {withCountry && network.country ? <span>, {country(network.country)}</span> : null}
    </span>
  )
}

export function Copy({ text, label = 'Copy' }) {
  const [state, setState] = useState(label)
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text)
      setState('Copied')
    } catch {
      setState('Select it by hand')
    }
    setTimeout(() => setState(label), 1800)
  }
  return <button type="button" className="quiet" onClick={copy} aria-live="polite">{state}</button>
}

export function Code({ children, label }) {
  return (
    <div className="snippet">
      <pre tabIndex={0} aria-label={label}><code>{children}</code></pre>
      <Copy text={children} />
    </div>
  )
}
