import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { count } from '../format.js'
import { bulk, labels, layOut } from '../spread.js'
import { LAND, WORLD } from '../world.js'

const PLAY_SECONDS = 6
const VERB = { visibility_loss: 'withdrew it', origin_change: 'saw it' }

const clock = (seconds) => (seconds < 60 ? `${seconds.toFixed(1)} s` : `${Math.floor(seconds / 60)} min ${String(Math.floor(seconds % 60)).padStart(2, '0')} s`)

/** Map replay. Each dot is a peer and changes at the time it reported. Plays once when scrolled into view. */
export function Spread({ kind, spread, usual }) {
  const blobs = useMemo(() => layOut(spread), [spread])
  const times = useMemo(() => blobs.flatMap((blob) => blob.times).sort((a, b) => a - b), [blobs])
  const end = Math.max(times.at(-1) ?? 0, 0.1)
  // 90% usually report within seconds and the rest take minutes, so the last
  // fifth of the slider covers the slow ones at a higher speed.
  const knee = Math.max(bulk(times), 0.1)
  const toTime = useCallback((p) => (p <= 0.8 ? (p / 0.8) * knee : knee + ((p - 0.8) / 0.2) * (end - knee)), [knee, end])
  const box = useRef(null)
  const [position, setPosition] = useState(1)
  const [playing, setPlaying] = useState(false)
  const now = position >= 1 ? end : toTime(position)
  const done = times.filter((at) => at <= now).length

  const play = useCallback(() => {
    setPosition(0)
    setPlaying(true)
  }, [])

  useEffect(() => {
    if (matchMedia('(prefers-reduced-motion: reduce)').matches) return
    const watcher = new IntersectionObserver(([entry]) => {
      if (!entry.isIntersecting) return
      watcher.disconnect()
      play()
    }, { threshold: 0.4 })
    watcher.observe(box.current)
    return () => watcher.disconnect()
  }, [play])

  useEffect(() => {
    if (!playing) return
    let frame
    let before
    const step = (at) => {
      const passed = before == null ? 0 : (at - before) / 1000 / PLAY_SECONDS
      before = at
      setPosition((old) => {
        const next = Math.min(1, old + passed)
        if (next >= 1) setPlaying(false)
        return next
      })
      frame = requestAnimationFrame(step)
    }
    frame = requestAnimationFrame(step)
    return () => cancelAnimationFrame(frame)
  }, [playing])

  return (
    <figure className="spread" data-kind={kind} ref={box}>
      <svg viewBox={`0 0 ${WORLD.width} ${WORLD.height}`} role="img" aria-label={`Map of ${count(times.length)} peers in ${blobs.length} cities. All of them reported within ${clock(end)}.`}>
        <path className="land" d={LAND} />
        {blobs.map((blob) => (
          <g key={blob.city}>
            <title>{`${blob.city}: ${blob.times.length} peers`}</title>
            {Math.hypot(blob.x - blob.home.x, blob.y - blob.home.y) > blob.r && <line x1={blob.home.x} y1={blob.home.y} x2={blob.x} y2={blob.y} />}
            {blob.dots.map((dot, index) => <circle key={index} cx={dot.x} cy={dot.y} r={2.6} data-done={dot.at <= now || undefined} />)}
          </g>
        ))}
        {labels(blobs, 11).map((label) => <text key={label.city} x={label.x} y={label.y} textAnchor={label.anchor}>{label.text}</text>)}
      </svg>
      <div className="spread-bar">
        <button type="button" onClick={() => (playing ? setPlaying(false) : position >= 1 ? play() : setPlaying(true))}>{playing ? 'Pause' : position >= 1 ? 'Replay' : 'Continue'}</button>
        <input
          type="range" min="0" max="1000" value={Math.round(position * 1000)}
          onChange={(event) => {
            setPlaying(false)
            setPosition(Number(event.target.value) / 1000)
          }}
          aria-label="Time since the first report"
          aria-valuetext={`${clock(now)}: ${count(done)} of ${count(times.length)} ${VERB[kind]}`}
        />
        <p><strong>{count(done)}</strong> {VERB[kind]} <span>after {clock(now)}</span></p>
      </div>
      <ul className="cities">
        {[...blobs].sort((a, b) => b.times.length - a.times.length).map(({ city, times: reported }) => {
          const n = reported.filter((at) => at <= now).length
          return <li key={city}><span>{city}</span><i style={{ '--share': n / reported.length }} aria-hidden="true" /><span>{count(n)} of {count(reported.length)}</span></li>
        })}
      </ul>
      <figcaption>
        Routers are shown at the city of the RIPE collector they peer with, and fill in at the time they {kind === 'visibility_loss' ? 'withdrew' : 'first saw the new origin for'} {spread.prefix}.
        {kind === 'visibility_loss' && usual > times.length && ` ${count(usual - times.length)} more normally carry the prefix but sent no withdrawal.`}
      </figcaption>
    </figure>
  )
}
