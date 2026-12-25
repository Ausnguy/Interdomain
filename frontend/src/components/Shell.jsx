import { useEffect, useRef, useState, useSyncExternalStore } from 'react'
import { Link, NavLink, Outlet, useLocation } from 'react-router-dom'
import { useApi } from '../api.js'
import { duration } from '../format.js'
import { Search } from './Search.jsx'

function Freshness({ status: { data, error } }) {
  if (error && !data) return <p className="fresh" data-state="offline">Can't reach the server</p>
  if (!data) return <p className="fresh">&nbsp;</p>
  const age = duration(data.feed_age_seconds)
  const text = {
    live: `Live, ${age} delay`,
    learning: 'Detector starting',
    delayed: `Delayed by ${age}`,
    offline: data.last_message_at ? `No data for ${age}` : 'No data yet',
  }[error ? 'offline' : data.state]
  return <p className="fresh" data-state={error ? 'offline' : data.state} role={!error && data.state === 'live' ? undefined : 'status'}>{text}</p>
}

const DARK = '(prefers-color-scheme: dark)'

function watchSystem(notify) {
  const query = matchMedia(DARK)
  query.addEventListener('change', notify)
  return () => query.removeEventListener('change', notify)
}

function Theme() {
  const [theme, setTheme] = useState(() => document.documentElement.dataset.theme ?? '')
  const system = useSyncExternalStore(watchSystem, () => matchMedia(DARK).matches)
  const dark = theme ? theme === 'night' : system

  const flip = () => {
    const next = dark ? 'day' : 'night'
    document.documentElement.dataset.theme = next
    try {
      localStorage.setItem('theme', next)
    } catch {
      // Storage is blocked, so the choice lasts until reload.
    }
    setTheme(next)
    dispatchEvent(new Event('themechange'))
  }

  return <button type="button" className="quiet theme" onClick={flip}>{dark ? 'Light mode' : 'Dark mode'}</button>
}

export function Shell() {
  const { pathname } = useLocation()
  // Asked for once here; pages read it with useOutletContext().
  const status = useApi('/v1/status', 10_000)
  const main = useRef(null)
  const first = useRef(true)

  useEffect(() => {
    if (first.current) {
      first.current = false
      return
    }
    scrollTo(0, 0)
    main.current.focus({ preventScroll: true })
  }, [pathname])

  return (
    <>
      <a className="skip" href="#main">Skip to content</a>
      <header className="top">
        <Link to="/" className="brand">Interdomain</Link>
        <nav aria-label="Main">
          <NavLink to="/" end>Events</NavLink>
          <NavLink to="/feed">Feed</NavLink>
          <NavLink to="/about">How it works</NavLink>
        </nav>
        <Search label="Find a network" placeholder="Network, AS number or IP" />
        <Freshness status={status} />
        <Theme />
      </header>
      <main id="main" ref={main} tabIndex={-1}><Outlet context={status} /></main>
      <footer>
        <p>
          Data from <a href="https://ris-live.ripe.net/">RIPE NCC RIS Live</a>. Not affiliated with the RIPE NCC.
        </p>
        <p><a href="https://github.com/Ausnguy/Interdomain">GitHub</a></p>
      </footer>
    </>
  )
}
