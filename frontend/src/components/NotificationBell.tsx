import { useEffect, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import type { NotificationItem } from '../api/types'
import { useI18n } from '../i18n/context'
import { useVocab } from '../i18n/vocab'
import { formatDateTimeIST, formatKg } from '../lib/format'
import { useNotifications } from '../notifications/context'

/** The human line for one notification, in the chosen language. */
function useNotificationText() {
  const { t } = useI18n()
  const { status } = useVocab()
  return (n: NotificationItem): string => {
    const crop = n.payload?.crop ? String(n.payload.crop) : ''
    const kg = n.payload?.quantity_kg ? formatKg(String(n.payload.quantity_kg)) : ''
    const vars = { crop, kg }
    switch (n.kind) {
      case 'order_requested':
        return t('notif.orderRequested', vars)
      case 'order_confirmed':
        return t('notif.orderConfirmed', vars)
      case 'order_cancelled':
        return t('notif.orderCancelled', vars)
      case 'order_completed':
        return t('notif.orderCompleted', vars)
      case 'shipment_assigned':
        return t('notif.shipmentAssigned', vars)
      case 'shipment_status':
        return t('notif.shipmentStatus', {
          ...vars,
          status: status(String(n.payload?.shipment_status ?? '')),
        })
      case 'pickup_details':
        return t(n.payload?.pickup_changed ? 'notif.pickupChanged' : 'notif.pickupDetails', vars)
      case 'receipt_confirmed':
        return t('notif.receiptConfirmed', vars)
      case 'issue_reported':
        return t('notif.issueReported', vars)
      case 'issue_responded':
        return t('notif.issueResponded', vars)
      case 'issue_closed':
        return t('notif.issueClosed', vars)
      default:
        return t('notif.title')
    }
  }
}

function useNotificationLink() {
  const navigate = useNavigate()
  return (n: NotificationItem) => {
    // Issue notifications open the order with the issue thread in view.
    if (n.kind.startsWith('issue_')) {
      if (n.order_id) navigate(`/orders/${n.order_id}#issues`)
      return
    }
    if (n.shipment_id) {
      const anchor = n.kind === 'pickup_details' ? '#pickup-details' : ''
      navigate(`/transporter?shipment=${n.shipment_id}${anchor}`)
      return
    }
    if (n.order_id) navigate(`/orders/${n.order_id}`)
  }
}

/** The bell, its unread badge, and the drop-down list. */
export function NotificationBell() {
  const { t } = useI18n()
  const { unread, items, loading, error, reload, markRead, markAllRead } = useNotifications()
  const [open, setOpen] = useState(false)
  const ref = useRef<HTMLDivElement>(null)
  const label = useNotificationText()
  const go = useNotificationLink()

  useEffect(() => {
    function onClick(e: MouseEvent) {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false)
    }
    document.addEventListener('mousedown', onClick)
    return () => document.removeEventListener('mousedown', onClick)
  }, [])

  return (
    <div className="relative" ref={ref}>
      <button
        onClick={() => setOpen((o) => !o)}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label={
          unread > 0 ? `${t('shell.notifications')} (${t('notif.unread', { n: unread })})` : t('shell.notifications')
        }
        data-testid="notification-bell"
        className="relative grid min-h-11 min-w-11 place-items-center rounded-lg border border-leaf-300 bg-white text-lg text-leaf-800"
      >
        <span aria-hidden>🔔</span>
        {unread > 0 && (
          <span
            data-testid="notification-badge"
            className="absolute -right-1 -top-1 grid h-5 min-w-5 place-items-center rounded-full bg-red-600 px-1 text-[11px] font-bold text-white"
          >
            {unread > 99 ? '99+' : unread}
          </span>
        )}
      </button>

      {open && (
        <div
          role="menu"
          className="absolute right-0 z-40 mt-2 w-[min(22rem,calc(100vw-1.5rem))] overflow-hidden rounded-xl border border-stone-200 bg-white shadow-lg"
        >
          <div className="flex items-center justify-between gap-2 border-b border-stone-100 px-4 py-2.5">
            <p className="text-sm font-bold text-stone-900">{t('notif.title')}</p>
            {unread > 0 && (
              <button
                className="min-h-9 rounded-md px-2 text-xs font-semibold text-leaf-700 hover:bg-leaf-50"
                onClick={() => void markAllRead()}
              >
                {t('notif.markAll')}
              </button>
            )}
          </div>

          <div className="max-h-[60vh] overflow-y-auto">
            {loading && items.length === 0 && (
              <p className="px-4 py-6 text-center text-sm text-stone-500">{t('common.loading')}</p>
            )}
            {error && (
              <div className="px-4 py-3">
                <p className="text-xs text-red-700">{error}</p>
                <button className="mt-1 text-xs font-semibold text-leaf-700 underline" onClick={reload}>
                  {t('common.retry')}
                </button>
              </div>
            )}
            {!loading && items.length === 0 && !error && (
              <p className="px-4 py-6 text-center text-sm text-stone-500">{t('notif.empty')}</p>
            )}
            <ul>
              {items.map((n) => {
                const unreadItem = !n.read_at
                return (
                  <li key={n.id} className="border-b border-stone-100 last:border-0">
                    <button
                      role="menuitem"
                      data-testid="notification-item"
                      data-kind={n.kind}
                      className={`flex w-full flex-col gap-0.5 px-4 py-3 text-left hover:bg-stone-50 ${unreadItem ? 'bg-leaf-50/60' : ''
                        }`}
                      onClick={() => {
                        if (unreadItem) void markRead(n.id)
                        setOpen(false)
                        go(n)
                      }}
                    >
                      <span className="flex items-start gap-2">
                        {unreadItem && (
                          <span aria-hidden className="mt-1.5 h-2 w-2 shrink-0 rounded-full bg-red-500" />
                        )}
                        <span className="flex-1 text-sm font-medium leading-snug text-stone-800">
                          {label(n)}
                        </span>
                      </span>
                      <span className="pl-4 text-[11px] text-stone-500">
                        {formatDateTimeIST(n.created_at)} ·{' '}
                        {n.kind.startsWith('issue_')
                          ? t('notif.viewIssue')
                          : n.shipment_id
                            ? t('notif.viewShipment')
                            : t('notif.viewOrder')}
                      </span>
                    </button>
                  </li>
                )
              })}
            </ul>
          </div>
        </div>
      )}
    </div>
  )
}

/** Full-page notification list, for a link from the bell. */
export function NotificationList() {
  const { t } = useI18n()
  const { items, unread, loading, error, reload, markRead, markAllRead } = useNotifications()
  const label = useNotificationText()
  const go = useNotificationLink()

  return (
    <div>
      <div className="mb-3 flex items-center justify-between gap-2">
        <h2 className="text-lg font-bold text-stone-900">{t('notif.title')}</h2>
        {unread > 0 && (
          <button
            className="min-h-10 rounded-lg border border-leaf-300 px-3 text-sm font-semibold text-leaf-800"
            onClick={() => void markAllRead()}
          >
            {t('notif.markAll')}
          </button>
        )}
      </div>
      {error && (
        <p className="mb-3 rounded-lg bg-red-50 p-3 text-sm text-red-800">
          {error}{' '}
          <button className="font-semibold underline" onClick={reload}>
            {t('common.retry')}
          </button>
        </p>
      )}
      {loading && items.length === 0 && <p className="text-sm text-stone-500">{t('common.loading')}</p>}
      {!loading && items.length === 0 && <p className="text-sm text-stone-500">{t('notif.empty')}</p>}
      <ul className="space-y-2">
        {items.map((n) => (
          <li key={n.id}>
            <button
              className={`w-full rounded-xl border p-3 text-left ${n.read_at ? 'border-stone-200 bg-white' : 'border-leaf-300 bg-leaf-50'
                }`}
              onClick={() => {
                if (!n.read_at) void markRead(n.id)
                go(n)
              }}
            >
              <p className="text-sm font-semibold text-stone-900">{label(n)}</p>
              <p className="mt-0.5 text-xs text-stone-500">{formatDateTimeIST(n.created_at)}</p>
            </button>
          </li>
        ))}
      </ul>
    </div>
  )
}
