import { useSyncExternalStore } from 'react'

// "Your network" lives in this browser only. The server never learns of it.
const KEY = 'my-network'
const listeners = new Set()
let cached

function read() {
  if (cached === undefined) {
    try {
      const value = JSON.parse(localStorage.getItem(KEY))
      cached = Number.isInteger(value?.asn) && typeof value.name === 'string' ? value : null
    } catch {
      cached = null
    }
  }
  return cached
}

export function pin(network) {
  cached = network ? { asn: network.asn, name: network.name } : null
  try {
    if (cached) localStorage.setItem(KEY, JSON.stringify(cached))
    else localStorage.removeItem(KEY)
  } catch {
    // Blocked storage: the choice lasts until the tab closes.
  }
  listeners.forEach((notify) => notify())
}

export const usePinned = () =>
  useSyncExternalStore((notify) => {
    listeners.add(notify)
    return () => listeners.delete(notify)
  }, read)
