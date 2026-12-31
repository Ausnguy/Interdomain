import { useSyncExternalStore } from 'react'

// One clock for the page, so every "12 min ago" moves together.
let now = Date.now()
let timer
const listeners = new Set()

function subscribe(notify) {
  if (!listeners.size) timer = setInterval(() => {
    now = Date.now()
    listeners.forEach((tell) => tell())
  }, 10_000)
  listeners.add(notify)
  return () => {
    listeners.delete(notify)
    if (!listeners.size) clearInterval(timer)
  }
}

export const useNow = () => useSyncExternalStore(subscribe, () => now)
