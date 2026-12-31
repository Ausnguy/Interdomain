import { useCallback, useEffect, useRef, useState } from 'react'

export class ApiError extends Error {
  constructor(status, message) {
    super(message)
    this.status = status
  }
}

export async function request(path, { signal, ...options } = {}) {
  const timeout = AbortSignal.timeout(12_000)
  let response

  try {
    response = await fetch(path, { ...options, signal: signal ? AbortSignal.any([signal, timeout]) : timeout })
  } catch (error) {
    if (signal?.aborted) throw error
    throw new ApiError(0, 'We could not reach the server. It may be us, it may be your connection.')
  }

  if (response.status === 204) return null

  const body = await response.json().catch(() => null)

  if (!response.ok) {
    const detail = body?.detail
    throw new ApiError(
      response.status,
      typeof detail === 'string' ? detail : detail?.[0]?.problem ?? 'The server gave an answer we could not read.',
    )
  }

  return body
}

/** Load a path, and again every `every` ms while the tab is visible. An
 *  earlier answer stays on screen when a refresh fails. */
export function useApi(path, every = 0) {
  const [state, setState] = useState({ path, data: null, error: null })
  const reload = useRef(() => {})

  useEffect(() => {
    if (!path) return
    const abort = new AbortController()
    let timer
    let first = true

    const load = async () => {
      clearTimeout(timer)
      // A page opened in a background tab still has to load once.
      if (first || !document.hidden) {
        first = false
        try {
          const data = await request(path, { signal: abort.signal })
          setState({ path, data, error: null })
        } catch (error) {
          if (abort.signal.aborted) return
          setState((old) => ({ path, data: old.path === path ? old.data : null, error }))
        }
      }
      if (every && !abort.signal.aborted) timer = setTimeout(load, every)
    }

    const onVisible = () => every && !document.hidden && load()
    reload.current = load
    load()
    document.addEventListener('visibilitychange', onVisible)

    return () => {
      abort.abort()
      clearTimeout(timer)
      document.removeEventListener('visibilitychange', onVisible)
    }
  }, [path, every])

  const again = useCallback(() => reload.current(), [])
  const current = state.path === path ? state : { data: null, error: null }
  return { data: current.data, error: current.error, loading: Boolean(path) && !current.data && !current.error, reload: again }
}
