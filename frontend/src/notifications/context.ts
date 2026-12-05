import { createContext, useContext } from 'react'
import type { NotificationItem } from '../api/types'

export interface NotificationsState {
  unread: number
  items: NotificationItem[]
  loading: boolean
  error: string | null
  reload: () => void
  markRead: (id: number) => Promise<void>
  markAllRead: () => Promise<void>
}

export const NotificationsContext = createContext<NotificationsState | null>(null)

/** The signed-in account's notifications and unread count. */
export function useNotifications(): NotificationsState {
  const ctx = useContext(NotificationsContext)
  if (!ctx) throw new Error('useNotifications must be used inside <NotificationsProvider>')
  return ctx
}
