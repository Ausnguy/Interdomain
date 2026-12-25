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
    learning: 'Listening, not judging yet',
    delayed: `Running ${age} late`,
    offline: data.last_message_at ? `Feed stopped ${age} ago` : 'No feed yet',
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
      // It will be forgotten on reload. Nothing worse.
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
        <Link to="/" className="brand">
          <svg width="22" height="22" viewBox="0 0 32 32" aria-hidden="true">
            <g fill="var(--sand)"><circle cx="6" cy="5" r="2.4" /><circle cx="16" cy="5" r="2.4" /><circle cx="26" cy="5" r="2.4" /><circle cx="6" cy="12" r="2.4" /><circle cx="16" cy="12" r="2.4" /><circle cx="26" cy="12" r="2.4" /></g>
            <path d="M2 18h28" stroke="currentColor" strokeWidth="2.4" />
            <circle cx="16" cy="26" r="4.6" fill="var(--loss)" />
          </svg>
          Interdomain
        </Link>
        <nav aria-label="Main">
          <NavLink to="/" end>Live</NavLink>
          <NavLink to="/feed">Get the feed</NavLink>
          <NavLink to="/about">How it works</NavLink>
        </nav>
        <Search label="Find a network" placeholder="Network, AS number or IP" />
        <Freshness status={status} />
        <Theme />
      </header>
      <main id="main" ref={main} tabIndex={-1}><Outlet context={status} /></main>
      <footer>
        <p>
          Routing data from <a href="https://ris-live.ripe.net/">RIPE NCC's RIS Live</a>. Not affiliated with, or endorsed by, the RIPE NCC.
          We see routes, not reasons.
        </p>
        <p><a href="https://github.com/Ausnguy/Interdomain">Source code</a></p>
      </footer>
    </>
  )
}
