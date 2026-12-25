import { useEffect, useId, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { request } from '../api.js'
import { count, country, directPath } from '../format.js'

const pathOf = (hit) => (hit.type === 'route' ? `/prefix/${hit.prefix}` : `/as/${hit.network.asn}`)

export function Search({ label, placeholder, large, autoFocus }) {
  const id = useId()
  const navigate = useNavigate()
  const [text, setText] = useState('')
  const [found, setFound] = useState({ for: '', hits: [], error: null })
  const [open, setOpen] = useState(false)
  const [active, setActive] = useState(-1)
  const query = text.trim()

  useEffect(() => {
    if (query.length < 2) return
    const abort = new AbortController()
    const timer = setTimeout(async () => {
      try {
        const hits = await request(`/v1/search?q=${encodeURIComponent(query)}`, { signal: abort.signal })
        setFound({ for: query, hits, error: null })
        setActive(-1)
      } catch (error) {
        if (!abort.signal.aborted) setFound({ for: query, hits: [], error: error.message })
      }
    }, 180)
    return () => {
      clearTimeout(timer)
      abort.abort()
    }
  }, [query])

  const hits = query.length >= 2 && found.for === query ? found.hits : []
  const searched = query.length >= 2 && found.for === query

  const go = (path) => {
    setText('')
    setOpen(false)
    navigate(path)
  }

  const submit = (event) => {
    event.preventDefault()
    const path = hits[active] ? pathOf(hits[active]) : directPath(query) ?? (hits[0] && pathOf(hits[0]))
    if (path) go(path)
    else setOpen(true)
  }

  const keys = (event) => {
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault()
      setOpen(true)
      if (hits.length) setActive((active + (event.key === 'ArrowDown' ? 1 : hits.length + (active < 0 ? 0 : -1))) % hits.length)
    } else if (event.key === 'Escape') setOpen(false)
  }

  const listed = open && query.length >= 2

  return (
    <form className={large ? 'search large' : 'search'} role="search" onSubmit={submit} onBlur={(event) => !event.currentTarget.contains(event.relatedTarget) && setOpen(false)}>
      <label htmlFor={id} className={large ? undefined : 'sr'}>{label}</label>
      <input
        id={id}
        value={text}
        onChange={(event) => {
          setText(event.target.value)
          setOpen(true)
        }}
        onFocus={() => setOpen(true)}
        onKeyDown={keys}
        placeholder={placeholder}
        role="combobox"
        aria-expanded={listed}
        aria-controls={`${id}-list`}
        aria-autocomplete="list"
        aria-activedescendant={active >= 0 ? `${id}-${active}` : undefined}
        autoComplete="off"
        autoCapitalize="none"
        spellCheck="false"
        maxLength={60}
        autoFocus={autoFocus}
      />
      <p className="sr" role="status">{listed && searched && hits.length ? `${hits.length} found` : ''}</p>
      {listed && (
        <div className="hits">
          <ul id={`${id}-list`} role="listbox" aria-label="Networks">
            {hits.map((hit, index) => (
              <li
                key={`${hit.prefix ?? ''}${hit.network.asn}`}
                id={`${id}-${index}`}
                role="option"
                aria-selected={index === active}
                onPointerDown={(event) => event.preventDefault()}
                onClick={() => go(pathOf(hit))}
              >
                <strong>{hit.network.name}</strong>
                <span>
                  {hit.type === 'route' ? `${hit.prefix}, from AS${hit.network.asn}` : `AS${hit.network.asn}, ${count(hit.prefix_count)} prefixes`}
                  {hit.network.country ? `, ${country(hit.network.country)}` : ''}
                </span>
              </li>
            ))}
          </ul>
          {searched && !hits.length && (
            <p role="status">{found.error ?? 'Nobody by that name announces routes we know. Try the AS number, or an IP address.'}</p>
          )}
        </div>
      )}
    </form>
  )
}
