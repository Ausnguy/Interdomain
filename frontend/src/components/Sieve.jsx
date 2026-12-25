import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { count, KINDS, plural, utcTime } from '../format.js'
import { grainScale, hang, isWithdrawal, jitter } from '../sieve.js'
import { Mark } from './Mark.jsx'

const MARK_ROW = 20

function useWidth(ref) {
  const [width, setWidth] = useState(0)
  useEffect(() => {
    const watcher = new ResizeObserver(([entry]) => setWidth(Math.round(entry.contentRect.width)))
    watcher.observe(ref.current)
    return () => watcher.disconnect()
  }, [ref])
  return width
}

/**
 * The last hour of routing updates as sand on a line, one column a minute.
 * What the detector let through hangs below. Every grain is `scale` real
 * updates; nothing here is invented for effect.
 */
export function Sieve({ activity, live, stale, selected, onSelect }) {
  const box = useRef(null)
  const canvas = useRef(null)
  const falling = useRef([])
  const [hover, setHover] = useState(null)
  const width = useWidth(box)
  const small = width > 0 && width < 640
  const columns = small ? 24 : 60
  const height = small ? 170 : 270
  const minutes = useMemo(() => activity.minutes.slice(-columns), [activity, columns])
  const events = activity.events
  const step = width / columns
  const across = Math.max(2, Math.floor((step - 3) / 4.2))
  const grain = (step - 3) / across
  const rows = Math.floor((height - 12) / grain)
  const scale = useMemo(
    () => grainScale(minutes.map((m) => ({ announcements: m.announcements ?? 0, withdrawals: m.withdrawals ?? 0 })), rows * across),
    [minutes, rows, across],
  )
  const start = Date.parse(minutes[0]?.minute)
  const perColumn = small ? 4 : 5
  const { piles, hidden } = useMemo(() => hang(events, start, columns, perColumn), [events, start, columns, perColumn])
  const active = hover ?? (selected == null ? null : minutes.findIndex((m) => m.minute === selected))
  const shown = active != null && active >= 0 ? minutes[active] : null

  // The newest minute is still filling. The database is a few seconds behind
  // the socket, so take whichever has counted more.
  const lastMinute = minutes.at(-1)
  const extra = live && lastMinute && live.minute === Date.parse(lastMinute.minute) ? live : null

  const draw = useCallback(
    (now) => {
      const surface = canvas.current
      if (!surface || !width) return false
      const ratio = Math.min(devicePixelRatio || 1, 2)
      if (surface.width !== Math.round(width * ratio)) {
        surface.width = Math.round(width * ratio)
        surface.height = Math.round(height * ratio)
      }
      const pen = surface.getContext('2d')
      const style = getComputedStyle(surface)
      const sand = style.getPropertyValue('--sand')
      const gone = style.getPropertyValue('--loss')
      pen.setTransform(ratio, 0, 0, ratio, 0, 0)
      pen.clearRect(0, 0, width, height)
      const size = grain * 0.74

      minutes.forEach((minute, column) => {
        const x0 = column * step + 1.5
        const last = column === columns - 1

        if (minute.announcements == null && !(last && extra)) {
          // No data is drawn as no data, never as a quiet minute.
          pen.strokeStyle = style.getPropertyValue('--line')
          pen.lineWidth = 1
          pen.beginPath()
          for (let y = 8; y < 64; y += 8) {
            pen.moveTo(x0, height - y)
            pen.lineTo(x0 + step - 4, height - y - 6)
          }
          pen.stroke()
          return
        }

        const announced = Math.max(minute.announcements ?? 0, last && extra ? extra.announcements : 0)
        const withdrawn = Math.max(minute.withdrawals ?? 0, last && extra ? extra.withdrawals : 0)
        const total = Math.round((announced + withdrawn) / scale)
        const lost = Math.round(withdrawn / scale)
        const fits = Math.min(total, rows * across)
        const seed = Date.parse(minute.minute) / 60000
        pen.globalAlpha = active == null || active < 0 || active === column ? 1 : 0.32

        for (let i = 0; i < fits; i++) {
          const row = Math.floor(i / across)
          // The pile has a ragged top: its last rows are filled out of order.
          const slot = i % across
          const x = x0 + (slot + 0.5 + (jitter(seed, i) - 0.5) * 0.42) * grain
          const y = height - (row + 0.5 + (jitter(i, seed) - 0.5) * 0.3) * grain
          pen.fillStyle = isWithdrawal(i, total, lost) ? gone : sand
          pen.fillRect(x - size / 2, y - size / 2, size, size)
        }

        if (total > fits) {
          pen.fillStyle = style.getPropertyValue('--ink')
          pen.fillRect(x0, 2, step - 4, 2)
        }
      })

      pen.globalAlpha = 1
      falling.current = falling.current.filter((g) => now - g.at < 520)
      for (const g of falling.current) {
        if (now < g.at) continue
        const t = (now - g.at) / 520
        pen.fillStyle = g.gone ? gone : sand
        pen.fillRect(g.x, (height - g.floor) * t * t, size, size)
      }
      return falling.current.length > 0
    },
    [minutes, width, height, step, grain, across, rows, scale, columns, active, extra],
  )

  useEffect(() => {
    let frame
    const loop = (now) => {
      if (draw(now)) frame = requestAnimationFrame(loop)
    }
    frame = requestAnimationFrame(loop)
    const theme = matchMedia('(prefers-color-scheme: dark)')
    const redraw = () => requestAnimationFrame(loop)
    theme.addEventListener('change', redraw)
    addEventListener('themechange', redraw)
    return () => {
      cancelAnimationFrame(frame)
      theme.removeEventListener('change', redraw)
      removeEventListener('themechange', redraw)
    }
  }, [draw])

  // Each second's updates fall in as the grains they add up to.
  const seen = useRef(0)
  useEffect(() => {
    if (!live || !width || live.count === seen.current) return
    seen.current = live.count
    if (matchMedia('(prefers-reduced-motion: reduce)').matches || document.hidden) return
    const now = performance.now()
    const total = Math.min(24, Math.round(live.second / scale))
    const filled = ((live.announcements + live.withdrawals) / scale / across) * grain
    for (let i = 0; i < total; i++) {
      falling.current.push({
        at: now + (i / Math.max(total, 1)) * 900,
        x: (columns - 1) * step + 2 + jitter(live.count, i) * (step - 6),
        floor: Math.min(filled, height - 20),
        gone: isWithdrawal(i, total, Math.round((live.withdrawnSecond / live.second) * total)),
      })
    }
  }, [live, width, scale, across, grain, step, columns, height])

  const move = (event) => {
    const x = event.clientX - box.current.getBoundingClientRect().left
    setHover(Math.max(0, Math.min(columns - 1, Math.floor(x / step))))
  }

  const keys = (event) => {
    const from = active != null && active >= 0 ? active : columns - 1
    const to = { ArrowLeft: from - 1, ArrowRight: from + 1, Home: 0, End: columns - 1 }[event.key]
    if (to != null) {
      event.preventDefault()
      onSelect(minutes[Math.max(0, Math.min(columns - 1, to))].minute)
    } else if (event.key === 'Escape') onSelect(null)
  }

  const describe = (minute, index) =>
    minute.announcements == null
      ? `${utcTime(minute.minute)} UTC. No data for this minute.`
      : `${utcTime(minute.minute)} UTC. ${count(minute.announcements + minute.withdrawals)} updates, ${count(minute.withdrawals)} of them withdrawals. ${plural(piles[index].length + hidden[index], 'event')}.`

  return (
    <figure className="sieve" data-stale={stale || undefined}>
      <div
        ref={box}
        className="sieve-box"
        role="slider"
        tabIndex={0}
        aria-label="Pick a minute of the last hour"
        aria-valuemin={0}
        aria-valuemax={columns - 1}
        aria-valuenow={active != null && active >= 0 ? active : columns - 1}
        aria-valuetext={shown ? describe(shown, active) : 'No minute picked'}
        onPointerMove={(event) => event.pointerType === 'mouse' && move(event)}
        onPointerLeave={() => setHover(null)}
        onClick={(event) => {
          const x = event.clientX - box.current.getBoundingClientRect().left
          const minute = minutes[Math.max(0, Math.min(columns - 1, Math.floor(x / step)))]?.minute
          onSelect(minute === selected ? null : minute)
        }}
        onKeyDown={keys}
      >
        <canvas ref={canvas} style={{ height }} aria-hidden="true" />
      </div>
      <div className="sieve-line" aria-hidden="true" />
      <div className="sieve-below" style={{ height: perColumn * MARK_ROW + 30 }}>
        {width > 0 &&
          piles.map((pile, column) =>
            pile.map((event, index) => (
              <Link
                key={event.id}
                to={`/event/${event.id}`}
                className="sieve-mark"
                data-dim={active != null && active >= 0 && active !== column ? '' : undefined}
                style={{ left: (column + 0.5) * step, top: 6 + index * MARK_ROW }}
                title={event.summary}
                tabIndex={-1}
                aria-hidden="true"
              >
                <Mark kind={event.kind} severity={event.severity} />
              </Link>
            )),
          )}
        {width > 0 &&
          hidden.map((n, column) =>
            n ? (
              <span key={column} className="sieve-more" style={{ left: (column + 0.5) * step, top: 4 + perColumn * MARK_ROW }}>
                +{n}
              </span>
            ) : null,
          )}
      </div>
      <figcaption>
        <p className="sieve-read">
          {shown ? describe(shown, active) : `One grain is ${count(scale)} updates. Below the line, what they added up to.`}
        </p>
        <ul className="legend">
          <li><i className="grain" /> announced</li>
          <li><i className="grain gone" /> withdrawn</li>
          {Object.entries(KINDS).map(([kind, { name }]) => (
            <li key={kind}><Mark kind={kind} severity="medium" /> {name.toLowerCase()}</li>
          ))}
        </ul>
      </figcaption>
    </figure>
  )
}
