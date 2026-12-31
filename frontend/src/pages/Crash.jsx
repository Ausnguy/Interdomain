import { Link } from 'react-router-dom'
import { useTitle } from '../useTitle.js'

export function NotFound() {
  useTitle('Page not found')
  return (
    <div className="page prose">
      <div className="band"><h1>Page not found</h1></div>
      <p>Go to the <Link to="/">event list</Link>, or search for a network above.</p>
    </div>
  )
}

export function Crash() {
  return (
    <main className="page prose">
      <h1>This page crashed</h1>
      <p><a href="/">Reload the event list</a>. If it keeps happening, please <a href="https://github.com/Ausnguy/Interdomain/issues">open an issue</a>.</p>
    </main>
  )
}
