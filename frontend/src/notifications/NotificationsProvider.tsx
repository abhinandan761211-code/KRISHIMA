import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { api, ApiError } from '../api/client'
import type { NotificationItem } from '../api/types'
import { useAuth } from '../auth/useAuth'
import { NotificationsContext, type NotificationsState } from './context'

/** How often the unread count refreshes while the app is open. */
const POLL_MS = 30_000

/**
 * Loads the account's notifications and keeps the badge fresh.
 *
 * Polling (rather than a socket) is deliberate for the pilot: it survives flaky
 * mobile networks and needs no extra server component. The count is refreshed
 * when the tab becomes visible again, so a phone that was in a pocket updates as
 * soon as it is unlocked.
 */
export function NotificationsProvider({ children }: { children: ReactNode }) {
  const { user } = useAuth()
  const [items, setItems] = useState<NotificationItem[]>([])
  const [unread, setUnread] = useState(0)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const inFlightRef = useRef(false)

  const load = useCallback(async () => {
    if (!user) {
      setItems([])
      setUnread(0)
      return
    }
    if (inFlightRef.current) return
    inFlightRef.current = true
    setLoading(true)
    try {
      const page = await api.notifications({ limit: 30 })
      setItems(page.items)
      setUnread(page.unread)
      setError(null)
      // Let screens that derive "what needs attention" from the same events
      // (the farmer's request count) refresh alongside the badge.
      window.dispatchEvent(new Event('krishima:notifications-loaded'))
    } catch (err) {
      // A failed poll must never blank the list or the badge.
      setError(err instanceof ApiError ? err.userMessage : 'Could not load notifications.')
    } finally {
      inFlightRef.current = false
      setLoading(false)
    }
  }, [user])

  useEffect(() => {
    void load()
  }, [load])

  useEffect(() => {
    if (!user) return
    const id = window.setInterval(() => void load(), POLL_MS)
    const onVisible = () => {
      if (document.visibilityState === 'visible') void load()
    }
    document.addEventListener('visibilitychange', onVisible)
    return () => {
      window.clearInterval(id)
      document.removeEventListener('visibilitychange', onVisible)
    }
  }, [user, load])

  // Notifications are created by another account's action, while this account may
  // be mid-request. A refresh is therefore debounced and skipped while one is in
  // flight: on a slow mobile link, firing several in parallel made a 300 ms call
  // take over a second and left the badge out of date longer than a single call.
  const timer = useRef<number | null>(null)
  const inFlight = useRef(false)
  const scheduleRefresh = useCallback(() => {
    if (timer.current !== null || inFlight.current) return
    timer.current = window.setTimeout(() => {
      timer.current = null
      void load()
    }, 250)
  }, [load])

  useEffect(() => {
    if (!user) return
    const onFocus = () => scheduleRefresh()
    window.addEventListener('focus', onFocus)
    window.addEventListener('krishima:notifications-changed', onFocus)
    return () => {
      window.removeEventListener('focus', onFocus)
      window.removeEventListener('krishima:notifications-changed', onFocus)
      if (timer.current !== null) window.clearTimeout(timer.current)
    }
  }, [user, scheduleRefresh])

  const markRead = useCallback(async (id: number) => {
    // Optimistic: the badge should drop immediately on a slow network.
    setItems((prev) =>
      prev.map((n) => (n.id === id && !n.read_at ? { ...n, read_at: new Date().toISOString() } : n)),
    )
    setUnread((u) => Math.max(0, u - (items.find((n) => n.id === id && !n.read_at) ? 1 : 0)))
    try {
      await api.markNotificationRead(id)
    } catch {
      // Re-sync from the server if the write did not stick.
      void load()
    }
  }, [items, load])

  const markAllRead = useCallback(async () => {
    setItems((prev) => prev.map((n) => ({ ...n, read_at: n.read_at ?? new Date().toISOString() })))
    setUnread(0)
    try {
      await api.markAllNotificationsRead()
    } catch {
      void load()
    }
  }, [load])

  const value = useMemo<NotificationsState>(
    () => ({ unread, items, loading, error, reload: () => void load(), markRead, markAllRead }),
    [unread, items, loading, error, load, markRead, markAllRead],
  )
  return <NotificationsContext.Provider value={value}>{children}</NotificationsContext.Provider>
}
