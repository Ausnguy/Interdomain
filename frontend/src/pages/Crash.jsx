import { Link } from 'react-router-dom'
import { useTitle } from '../useTitle.js'

export function NotFound() {
  useTitle('No route')
  return (
    <div className="page prose">
      <h1>No route to this page.</h1>
      <p>Somebody withdrew it, or it was never announced. <Link to="/">The live page</Link> is still reachable.</p>
    </div>
  )
}

export function Crash() {
  return (
    <main className="page prose">
      <h1>This page broke.</h1>
      <p>That one is on us, not on BGP. <a href="/">Reload the live page</a>.</p>
    </main>
  )
}
