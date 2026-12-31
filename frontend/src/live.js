import { useEffect, useEffectEvent, useState } from 'react'

export const feedAddress = (query = '') =>
  `${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/v1/stream${query}`

/** One websocket for as long as the component lives. Reconnects by itself and
 *  asks for whatever it missed. Returns connecting, open or down. */
export function useFeed(query, onMessage, enabled = true) {
  const [state, setState] = useState('connecting')
  const receive = useEffectEvent(onMessage)

  useEffect(() => {
    if (!enabled) return
    let socket
    let timer
    let silence
    let failures = 0
    let last = null
    let stopped = false

    const connect = () => {
      const url = new URL(feedAddress(query))
      if (last != null) {
        url.searchParams.delete('last')
        url.searchParams.set('after', last)
      }
      const replaying = url.searchParams.has('after') || url.searchParams.has('last')
      socket = new WebSocket(url)

      const alive = () => {
        clearTimeout(silence)
        // Heartbeats come every 15 seconds, so 40 without a word is a dead line.
        silence = setTimeout(() => socket.close(), 40_000)
      }

      socket.onopen = () => {
        setState('open')
        alive()
      }
      socket.onmessage = ({ data }) => {
        alive()
        const message = JSON.parse(data)
        // A refusal also opens first, so only a hello means it worked.
        if (message.type === 'hello') failures = 0
        // While a replay is still coming, hello's number is not ours yet.
        if (message.seq && !(message.type === 'hello' && replaying)) last = Math.max(last ?? 0, message.seq)
        receive(message)
      }
      socket.onclose = () => {
        clearTimeout(silence)
        if (stopped) return
        setState('down')
        failures += 1
        timer = setTimeout(connect, Math.min(30_000, 1000 * 2 ** failures) * (0.5 + Math.random() / 2))
      }
    }

    connect()
    return () => {
      stopped = true
      clearTimeout(timer)
      clearTimeout(silence)
      socket.close()
    }
  }, [query, enabled])

  return state
}
