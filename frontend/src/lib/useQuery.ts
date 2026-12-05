import { useCallback, useEffect, useState } from 'react'
import { ApiError } from '../api/client'

export interface QueryResult<T> {
  data: T | null
  loading: boolean
  error: ApiError | null
  reload: () => void
  setData: (updater: T | ((prev: T | null) => T | null)) => void
}

/** Fetch for one (fetcher, deps, nonce) key. Kept so a remount can reuse it. */
interface Pending<T> {
  data: T | null
  error: ApiError | null
  promise: Promise<void>
}

/**
 * Minimal async loader with loading/error state and a `reload` action.
 * `deps` controls when the fetcher re-runs (like useEffect dependencies).
 *
 * Dev-mode safety: React StrictMode mounts, unmounts and remounts every effect. A
 * naive loader therefore fires two identical requests and can drop the reply of the
 * one that completes. Requests are **deduplicated per key** here and a reply is
 * accepted whenever its key is still current, so a remount reuses the in-flight
 * request instead of starting a second one — which matters when each round trip to
 * a remote database costs hundreds of milliseconds.
 */
export function useQuery<T>(fetcher: () => Promise<T>, deps: unknown[] = []): QueryResult<T> {
  const [nonce, setNonce] = useState(0)
  const [state, setState] = useState<{ data: T | null; loading: boolean; error: ApiError | null }>(
    { data: null, loading: true, error: null },
  )
  const [cache] = useState(() => new Map<string, Pending<T>>())

  const signature = JSON.stringify(deps)
  const requestKey = `${signature}#${nonce}`

  useEffect(() => {
    let entry = cache.get(requestKey)
    if (!entry) {
      const fresh: Pending<T> = { data: null, error: null, promise: Promise.resolve() }
      fresh.promise = fetcher()
        .then((result) => {
          fresh.data = result
        })
        .catch((err: unknown) => {
          fresh.error = err instanceof ApiError ? err : new ApiError(0, 'Unexpected error')
        })
      cache.set(requestKey, fresh)
      entry = fresh
    }

    let active = true
    setState((prev) => ({ ...prev, loading: true }))
    void entry.promise.then(() => {
      if (!active) return
      setState({ data: entry.data, loading: false, error: entry.error })
    })
    return () => {
      active = false
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [requestKey])

  const reload = useCallback(() => setNonce((n) => n + 1), [])
  const setData = useCallback<QueryResult<T>['setData']>((updater) => {
    setState((prev) => ({
      ...prev,
      data: typeof updater === 'function' ? (updater as (p: T | null) => T | null)(prev.data) : updater,
    }))
  }, [])

  return { data: state.data, loading: state.loading, error: state.error, reload, setData }
}
