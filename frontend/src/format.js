const number = new Intl.NumberFormat('en')
const regions = new Intl.DisplayNames(['en'], { type: 'region' })

export const count = (value) => (value == null ? '' : number.format(value))

export const plural = (value, one, many = `${one}s`) => `${count(value)} ${value === 1 ? one : many}`

export function country(code) {
  if (!code) return ''
  try {
    return regions.of(code) ?? code
  } catch {
    return code
  }
}

/** 45 s, 12 min, 3 h 5 min, 2 d 4 h. */
export function duration(seconds) {
  if (seconds == null) return ''
  const s = Math.max(0, Math.round(seconds))
  if (s < 60) return `${s} s`
  const minutes = Math.floor(s / 60)
  if (minutes < 60) return `${minutes} min`
  const hours = Math.floor(minutes / 60)
  if (hours < 24) return minutes % 60 ? `${hours} h ${minutes % 60} min` : `${hours} h`
  return hours % 24 ? `${Math.floor(hours / 24)} d ${hours % 24} h` : `${Math.floor(hours / 24)} d`
}

export const utcTime = (iso) => (iso ? new Date(iso).toISOString().slice(11, 16) : '')

export function utcDay(iso) {
  return new Date(iso).toLocaleDateString('en-GB', { timeZone: 'UTC', day: 'numeric', month: 'long' })
}

export const localTime = (iso) => new Date(iso).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'long' })

export const KINDS = {
  visibility_loss: { name: 'Visibility loss', short: 'lost' },
  origin_change: { name: 'Origin change', short: 'origin' },
  flapping: { name: 'Flapping', short: 'flap' },
}

export const RPKI = {
  valid: 'valid',
  not_found: 'not found',
  invalid_origin: 'invalid (origin AS)',
  invalid_length: 'invalid (max length)',
}

export const since = (iso) => (iso ? `since ${utcTime(iso)} UTC on ${utcDay(iso)}` : 'so far')

/** Status column text. */
export function outcome(event, now = Date.now()) {
  if (event.status === 'open') {
    const lasted = duration((now - Date.parse(event.started_at)) / 1000)
    return `ongoing, ${lasted}`
  }

  const lasted = duration(event.duration_seconds)

  return (
    {
      restored: `restored after ${lasted}`,
      not_restored: 'not restored after 6 h',
      interrupted: 'end not recorded',
      settled: event.kind === 'flapping' ? `stopped after ${lasted}` : 'became permanent',
      reverted: `ended after ${lasted}`,
    }[event.outcome] ?? 'closed'
  )
}

/** The summary without what the page shows elsewhere, split after the leading network name. */
export function headline(event) {
  const text = event.summary.replace(/ No RPKI record\.$/, '').replace(/, now restored\.$/, '').replace(/\.$/, '')
  const name = [event.new_origin?.name, event.network.name].find((n) => n && text.startsWith(n)) ?? ''
  return { name, rest: text.slice(name.length), text }
}

/** Where a typed search should go when it is already an address. */
export function directPath(text) {
  const value = text.trim()
  const asn = value.match(/^(?:as)?\s*(\d{1,10})$/i)
  if (asn && Number(asn[1]) <= 4294967295) return `/as/${Number(asn[1])}`
  if (/^[\d.]+(\/\d{1,2})?$/.test(value) && value.split('.').length === 4) return `/prefix/${value}`
  if (value.includes(':') && /^[\da-f:.]+(\/\d{1,3})?$/i.test(value)) return `/prefix/${value.toLowerCase()}`
  return null
}

/** The feed address for a filter. Shared by the live console and the snippets. */
export function feedQuery(filter) {
  const query = new URLSearchParams()
  for (const [field, name] of [['kinds', 'kind'], ['asns', 'asn'], ['prefixes', 'prefix'], ['countries', 'country']]) {
    for (const value of filter[field] ?? []) query.append(name, value)
  }
  if (filter.min_severity && filter.min_severity !== 'low') query.set('min_severity', filter.min_severity)
  const text = query.toString()
  return text ? `?${text}` : ''
}
